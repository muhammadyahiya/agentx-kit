"""Goal-driven pattern: iterate toward a user-defined goal until all criteria pass.

The loop stops when the checker judges every ``done_criterion`` satisfied. The
user supplies the goal, the checkable criteria, and (optionally) an evidence
function; everything else is the standard bounded, verified loop.
"""
from __future__ import annotations

from typing import Callable

from ..config import LoopConfig
from ..engine import LoopEngine


def build_engine(
    goal: str,
    done_criteria: list[str],
    evidence_fn: Callable | None = None,
    config: LoopConfig | None = None,
    **cfg_kwargs,
) -> LoopEngine:
    """Return a ``LoopEngine`` that iterates toward ``goal`` until ``done_criteria`` pass."""
    if config is None:
        config = LoopConfig(
            name="goal-driven",
            purpose=goal,
            done_criteria=list(done_criteria),
            **cfg_kwargs,
        )
    engine = LoopEngine(config)
    if evidence_fn is not None:
        engine.evidence(evidence_fn)
    else:
        engine.evidence(lambda subject: {"goal": goal, "done_criteria": list(done_criteria)})
    return engine
