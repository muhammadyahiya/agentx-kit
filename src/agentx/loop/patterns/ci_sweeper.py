"""CI-sweeper pattern: investigate failing CI checks on a repo's default branch.

Evidence is the latest workflow runs + their conclusions (GitHub Actions API).
The maker proposes a likely cause + fix for each failure; the checker verifies
the proposal references a real failing run, not an invented one.
"""
from __future__ import annotations

import os

from ..config import AutonomyTier, LoopConfig, TriggerType
from ..engine import LoopEngine
from ._common import http_get_json


def _headers() -> dict:
    h = {"Accept": "application/vnd.github+json", "User-Agent": "agentx-loop/1.0"}
    token = os.environ.get("GITHUB_TOKEN", "")
    if token:
        h["Authorization"] = f"Bearer {token}"
    return h


def fetch_evidence(repo: str | None) -> dict:
    """Gather recent workflow runs for ``owner/repo`` and flag failures."""
    if not repo or "/" not in repo:
        return {"ok": False, "error": "repo must be 'owner/name'"}
    res = http_get_json(f"https://api.github.com/repos/{repo}/actions/runs?per_page=20", _headers())
    if not res["ok"]:
        return {"ok": False, "error": res["error"], "repo": repo}
    runs = [
        {"id": r["id"], "name": r.get("name"), "status": r.get("status"),
         "conclusion": r.get("conclusion"), "branch": r.get("head_branch"), "event": r.get("event")}
        for r in res["data"].get("workflow_runs", [])
    ]
    failures = [r for r in runs if r.get("conclusion") == "failure"]
    return {"ok": True, "repo": repo, "run_count": len(runs), "failures": failures}


def build_engine(repo: str = "", config: LoopConfig | None = None, **cfg_kwargs) -> LoopEngine:
    """Return a ``LoopEngine`` wired to sweep CI failures for ``repo``."""
    if config is None:
        config = LoopConfig(
            name="ci-sweeper",
            purpose=f"Diagnose failing CI runs for {repo or '<repo>'} against real run data.",
            trigger_type=TriggerType.CRON,
            schedule="*/30 * * * *",
            autonomy_tier=AutonomyTier.L1,
            done_criteria=["each diagnosis references a real failing run id"],
            **cfg_kwargs,
        )
    engine = LoopEngine(config)
    engine.evidence(fetch_evidence)
    return engine
