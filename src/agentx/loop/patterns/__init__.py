"""Built-in loop patterns — each exposes ``build_engine(**opts) -> LoopEngine``.

Look one up by its CLI name (hyphenated) via ``get_pattern`` / ``PATTERNS``::

    from agentx.loop.patterns import get_pattern
    engine = get_pattern("equity-research")()   # build_engine()
"""
from __future__ import annotations

from typing import Callable

from . import ci_sweeper, daily_triage, equity_research, goal_driven, pr_babysitter

# CLI name → the module's build_engine factory.
PATTERNS: dict[str, Callable] = {
    "equity-research": equity_research.build_engine,
    "daily-triage": daily_triage.build_engine,
    "pr-babysitter": pr_babysitter.build_engine,
    "ci-sweeper": ci_sweeper.build_engine,
    "goal-driven": goal_driven.build_engine,
}

PATTERN_NAMES = tuple(PATTERNS)


def get_pattern(name: str) -> Callable:
    """Return the ``build_engine`` factory for a pattern name, or raise ``KeyError``."""
    if name not in PATTERNS:
        raise KeyError(f"Unknown pattern {name!r}; choose from {list(PATTERNS)}")
    return PATTERNS[name]


def list_patterns() -> list[str]:
    return list(PATTERNS)


__all__ = ["PATTERNS", "PATTERN_NAMES", "get_pattern", "list_patterns"]
