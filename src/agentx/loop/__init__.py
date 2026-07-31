"""agentx.loop — Loop Engineering: design systems that prompt agents, not prompts to agents.

A loop runs ``evidence → triage → maker → adversarial checker → gate → state``,
bounded by retries and a token budget, with an independent verifier (a different
model from the maker) as the correctness guarantee and guaranteed escalation on
exhaustion.

    from agentx.loop import LoopEngine, LoopConfig, Verdict

    engine = LoopEngine(LoopConfig(name="my-loop"))

    @engine.evidence
    def gather(subject): ...

Public API is kept import-cheap: models/agents build lazily on first run.
"""
from __future__ import annotations

from .config import AutonomyTier, LoopConfig, TriggerType, infer_provider
from .engine import LoopEngine
from .memory import MemoryManager
from .state import StateManager
from .verify import Verdict

__all__ = [
    "LoopEngine",
    "LoopConfig",
    "Verdict",
    "AutonomyTier",
    "TriggerType",
    "StateManager",
    "MemoryManager",
    "infer_provider",
]
