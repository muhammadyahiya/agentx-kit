"""``run_loop`` — drive a loop from the CLI (or a scaffolded project).

Three inspection modes matter as much as the real run:

* ``--evidence`` prints the raw tool output with **no** LLM call (debug the tools).
* ``--naive``    runs a single maker prompt with **no** evidence and **no** checker —
  the baseline that hallucinates. Seeing it next to a real run is the whole lesson.
* ``--dry-run``  gathers evidence and plans, but writes nothing.
"""
from __future__ import annotations

from pathlib import Path

from rich.console import Console

from .config import LoopConfig
from .engine import LoopEngine

console = Console()


def _build_engine(pattern: str | None, loop_md: str, **pattern_opts) -> LoopEngine:
    """Build an engine from a built-in pattern name, else from a LOOP.md contract."""
    if pattern:
        from .patterns import get_pattern

        return get_pattern(pattern)(**pattern_opts)
    if Path(loop_md).exists():
        return LoopEngine.from_config(loop_md)
    raise FileNotFoundError(
        f"No pattern given and no {loop_md} found. Pass a pattern or run inside a loop project."
    )


def _naive(config: LoopConfig, subject: str | None) -> dict:
    """The baseline: one maker prompt, no evidence, no verification."""
    from langchain_core.messages import HumanMessage, SystemMessage

    from ..providers import get_chat_model

    provider, model = config.resolved_maker
    console.print(
        "⚠ NAIVE baseline — no evidence, no verification. This is what the loop replaces; "
        "expect fabricated numbers and overconfidence.",
        style="yellow bold",
    )
    llm = get_chat_model(provider, model, temperature=config.temperature)
    prompt = config.purpose or "Complete the task."
    resp = llm.invoke([SystemMessage(prompt), HumanMessage(f"SUBJECT: {subject or 'N/A'}")])
    text = str(resp.content or "")
    console.print(text)
    return {"mode": "naive", "subject": subject, "output": text}


def run_loop(
    subjects: list[str] | None = None,
    naive: bool = False,
    dry_run: bool = False,
    evidence_only: bool = False,
    pattern: str | None = None,
    loop_md: str = "LOOP.md",
    **pattern_opts,
) -> dict:
    """Run (or inspect) a loop; returns a summary dict."""
    engine = _build_engine(pattern, loop_md, **pattern_opts)
    subject = subjects[0] if subjects else None

    if evidence_only:
        evidence = engine._evidence(subject) if engine._evidence else {"note": "no evidence function registered"}
        console.print_json(data=evidence)
        return {"mode": "evidence", "subject": subject, "evidence": evidence}

    if naive:
        return _naive(engine.config, subject)

    if dry_run:
        evidence = engine._evidence(subject) if engine._evidence else {}
        console.print(f"[dim]dry-run — would run {engine.config.name} over {subjects or ['(once)']}[/dim]")
        console.print_json(data={"evidence_keys": list(evidence)})
        return {"mode": "dry-run", "subjects": subjects, "evidence": evidence}

    verdicts = engine.run(subjects)
    return {
        "mode": "run",
        "loop": engine.config.name,
        "subjects": subjects,
        "results": [v.to_dict() for v in verdicts],
        "approved": sum(1 for v in verdicts if v.passed),
        "total": len(verdicts),
    }
