"""Loop Readiness audit + cost estimation.

``score_loop`` grades a loop against 7 principles (0–2 each, 14 max, ≥10 = ready).
The principles encode the spec's non-negotiables: an independent verifier, evidence
grounding, bounded retries, a budget cap, persistent state, a guaranteed escalation
path, and guardrails matched to the autonomy tier.
"""
from __future__ import annotations

from .config import AutonomyTier, LoopConfig

_MAX = 14
_READY_THRESHOLD = 10


def _principle(name: str, score: int, notes: str) -> dict:
    return {"name": name, "score": score, "notes": notes}


def score_loop(engine) -> dict:
    """Score a live ``LoopEngine`` (knows which callbacks are registered)."""
    cfg: LoopConfig = engine.config
    has_evidence = engine._evidence is not None
    has_escalate = engine._on_escalate is not None
    return _assemble(cfg, has_evidence=has_evidence, has_escalate=has_escalate, live=True)


def score_from_directory(suggest: bool = False, loop_md: str = "LOOP.md") -> dict:
    """Score a loop from its ``LOOP.md`` contract (config-only view)."""
    cfg = LoopConfig.from_loop_md(loop_md)
    # From a contract alone we can't see registered callbacks; infer intent from config.
    result = _assemble(cfg, has_evidence=None, has_escalate=None, live=False)
    if not suggest:
        result.pop("suggestions", None)
    return result


def _assemble(cfg: LoopConfig, has_evidence, has_escalate, live: bool) -> dict:
    principles: list[dict] = []
    suggestions: list[str] = []

    # 1. Independent verification — the central guarantee.
    if cfg.resolved_checker != cfg.resolved_maker:
        principles.append(_principle("Independent verification", 2, f"checker {cfg.checker_model} ≠ maker {cfg.maker_model}"))
    else:  # pragma: no cover - LoopConfig forbids this at construction
        principles.append(_principle("Independent verification", 0, "checker and maker are identical"))
        suggestions.append("Use a different checker_model than maker_model.")

    # 2. Evidence grounding.
    if has_evidence is True:
        principles.append(_principle("Evidence grounding", 2, "an evidence function is registered"))
    elif has_evidence is False:
        principles.append(_principle("Evidence grounding", 0, "no evidence function — maker may hallucinate"))
        suggestions.append("Register an @engine.evidence gatherer so claims are grounded.")
    else:
        principles.append(_principle("Evidence grounding", 1, "declared via LOOP.md (not verifiable from the contract)"))

    # 3. Bounded retries.
    if 1 <= cfg.max_attempts <= 10:
        principles.append(_principle("Bounded retries", 2, f"max_attempts={cfg.max_attempts}"))
    else:
        principles.append(_principle("Bounded retries", 1, f"max_attempts={cfg.max_attempts} is unusually high"))
        suggestions.append("Keep max_attempts ≤ 10 to bound cost.")

    # 4. Budget cap.
    if cfg.max_tokens_per_run > 0 and 50 <= cfg.pause_at_budget_pct <= 99:
        principles.append(_principle("Budget cap", 2, f"{cfg.max_tokens_per_run:,} tokens, brake at {cfg.pause_at_budget_pct}%"))
    else:  # pragma: no cover - bounds enforced by LoopConfig
        principles.append(_principle("Budget cap", 1, "budget or soft brake is weak"))

    # 5. Persistent state — the engine always wires a StateManager.
    principles.append(_principle("Persistent state", 2, "STATE.md + STATE.json + run-log.jsonl"))

    # 6. Escalation path.
    if has_escalate is True:
        principles.append(_principle("Escalation path", 2, "on_escalate handler registered"))
    elif has_escalate is False:
        principles.append(_principle("Escalation path", 1, "loop escalates to logs; no custom handler"))
        suggestions.append("Register @engine.on_escalate to notify a human on exhaustion.")
    else:
        principles.append(_principle("Escalation path", 1, f"escalate_after={cfg.escalate_after} declared"))

    # 7. Guardrails matched to autonomy tier.
    has_guards = bool(cfg.guardrails or cfg.denylist)
    if cfg.autonomy_tier == AutonomyTier.L3 and not has_guards:
        principles.append(_principle("Guardrails & autonomy", 0, "L3 (unattended) with no guardrails/denylist"))
        suggestions.append("L3 requires explicit guardrails + a denylist. Start at L1/L2.")
    elif has_guards:
        principles.append(_principle("Guardrails & autonomy", 2, f"{len(cfg.guardrails)} guardrails, tier {cfg.autonomy_tier.value}"))
    else:
        principles.append(_principle("Guardrails & autonomy", 1, f"tier {cfg.autonomy_tier.value}, no guardrails yet"))
        suggestions.append("Add guardrails describing what the loop must never do.")

    total = sum(p["score"] for p in principles)
    return {
        "principles": principles,
        "total": total,
        "max": _MAX,
        "loop_ready": total >= _READY_THRESHOLD,
        "suggestions": suggestions,
    }


def estimate_cost(config: LoopConfig, dry_run: bool = False) -> dict:
    """Rough token + dollar estimate for one full run (all attempts)."""
    # Assume each attempt roughly saturates a fraction of the budget across
    # triage+maker+checker; the run is hard-capped at max_tokens_per_run.
    per_attempt = config.max_tokens_per_run // max(1, config.max_attempts)
    expected_tokens = min(config.max_tokens_per_run, per_attempt * config.max_attempts)

    try:
        from ..insights.tokens import estimate_cost as _price

        # Split the estimate ~ 60/40 input/output for a rough dollar figure.
        maker_cost = _price(int(expected_tokens * 0.6), int(expected_tokens * 0.4), model=config.maker_model)
    except Exception:  # noqa: BLE001
        maker_cost = 0.0

    return {
        "loop": config.name,
        "maker_model": config.maker_model,
        "checker_model": config.checker_model,
        "max_attempts": config.max_attempts,
        "budget_tokens": config.max_tokens_per_run,
        "expected_tokens_per_run": expected_tokens,
        "estimated_usd_per_run": round(maker_cost, 4),
        "dry_run": dry_run,
    }


def estimate_cost_from_directory(dry_run: bool = False, loop_md: str = "LOOP.md") -> dict:
    return estimate_cost(LoopConfig.from_loop_md(loop_md), dry_run=dry_run)
