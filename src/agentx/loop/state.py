"""``StateManager`` — memory that survives the process.

Every iteration writes three artifacts:

* ``STATE.json`` — machine-readable full state (last run + rolling history).
* ``STATE.md``   — the same, human-readable, compact enough to fit a context window.
* ``.loop/run-log.jsonl`` — append-only audit trail, one line per iteration.

Nothing the loop needs to continue lives only in memory: restart the process,
reload ``STATE.json``, and keep going.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from .verify import Verdict


class StateManager:
    """Reads/writes the persistent state for one loop."""

    def __init__(self, loop_name: str, root: Path | str | None = None):
        self.loop_name = loop_name
        self.root = Path(root) if root else Path.cwd() / ".loop"
        self.root.mkdir(parents=True, exist_ok=True)
        self.state_json = self.root / "STATE.json"
        self.state_md = self.root / "STATE.md"
        self.run_log = self.root / "run-log.jsonl"

    def load(self) -> dict:
        """Return the current state dict (empty if the loop has never run)."""
        if self.state_json.exists():
            try:
                return json.loads(self.state_json.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                return {}
        return {}

    def update(self, subject: str | None, verdict: Verdict, tokens: int) -> dict:
        """Record one iteration: append to the log, refresh STATE.json + STATE.md."""
        entry = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "loop": self.loop_name,
            "subject": subject,
            "verdict": verdict.label,
            "score": verdict.score,
            "attempt": verdict.attempt,
            "tokens": int(tokens),
            "violations": list(verdict.violations),
        }
        with self.run_log.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")

        state = self.load()
        state["loop"] = self.loop_name
        state["last_run"] = entry
        state.setdefault("runs", []).append(entry)
        self.state_json.write_text(json.dumps(state, indent=2), encoding="utf-8")
        self._write_state_md(state)
        return state

    def history(self, n: int = 10) -> list[dict]:
        """Return the last ``n`` run-log entries (newest last)."""
        if not self.run_log.exists():
            return []
        lines = self.run_log.read_text(encoding="utf-8").strip().splitlines()
        return [json.loads(line) for line in lines[-n:] if line.strip()]

    def _write_state_md(self, state: dict) -> None:
        last = state.get("last_run", {})
        runs = state.get("runs", [])
        approved = sum(1 for r in runs if r.get("verdict") == "APPROVE")
        total = len(runs)
        history = "\n".join(
            f"- `{r['ts']}` · {r['verdict']} · {r['score']}/100 · {r.get('subject') or '—'}"
            for r in runs[-20:]
        )
        md = (
            f"# Loop State — {self.loop_name}\n\n"
            f"**Last run:** {last.get('ts', 'never')}  \n"
            f"**Last verdict:** {last.get('verdict', '—')} "
            f"(score {last.get('score', '—')}/100)  \n"
            f"**Subject:** {last.get('subject') or '—'}  \n"
            f"**Tokens (last run):** {last.get('tokens', 0):,}  \n\n"
            f"## Run history ({approved}/{total} approved)\n\n"
            f"{history}\n"
        )
        self.state_md.write_text(md, encoding="utf-8")
