"""Tests for agentx.loop.config — the checker≠maker guard, provider inference, LOOP.md."""
from __future__ import annotations

import pytest

from agentx.loop.config import AutonomyTier, LoopConfig, TriggerType, infer_provider


@pytest.mark.parametrize("model,provider", [
    ("claude-haiku-4-5", "anthropic"),
    ("claude-sonnet-4-6", "anthropic"),
    ("gpt-4o-mini", "openai"),
    ("o4-mini", "openai"),
    ("gemini-2.5-pro", "gemini"),
    ("llama3.2", "ollama"),
    ("anthropic/claude-sonnet-4.6", "anthropic"),
    ("openai/gpt-4o-mini", "openai"),
    ("google/gemini-2.0-flash-001", "gemini"),
])
def test_infer_provider(model, provider):
    assert infer_provider(model) == provider


def test_checker_must_differ_from_maker():
    with pytest.raises(ValueError, match="checker_model must differ"):
        LoopConfig(name="bad", maker_model="claude-sonnet-4-6", checker_model="claude-sonnet-4-6")


def test_checker_differs_ok_with_different_models():
    cfg = LoopConfig(name="ok", maker_model="claude-sonnet-4-6", checker_model="claude-haiku-4-5")
    assert cfg.resolved_maker == ("anthropic", "claude-sonnet-4-6")
    assert cfg.resolved_checker == ("anthropic", "claude-haiku-4-5")


def test_same_model_different_provider_is_allowed():
    # Same model id but explicitly different providers → not the same blind spot.
    cfg = LoopConfig(
        name="x", maker_model="gpt-4o", checker_model="gpt-4o",
        maker_provider="openai", checker_provider="azure",
    )
    assert cfg.resolved_maker != cfg.resolved_checker


def test_triage_defaults_to_checker():
    cfg = LoopConfig(name="x")
    assert cfg.resolved_triage == cfg.resolved_checker


def test_defaults_and_bounds():
    cfg = LoopConfig(name="x")
    assert cfg.max_attempts == 3
    assert cfg.autonomy_tier == AutonomyTier.L2
    assert cfg.trigger_type == TriggerType.MANUAL
    with pytest.raises(ValueError):
        LoopConfig(name="x", pause_at_budget_pct=10)  # below the 50 floor


def test_from_loop_md(tmp_path):
    pytest.importorskip("yaml")
    loop_md = tmp_path / "LOOP.md"
    loop_md.write_text(
        "---\n"
        "name: equity-demo\n"
        "purpose: research a ticker\n"
        "trigger:\n"
        "  type: cron\n"
        "  schedule: '0 9 * * 1-5'\n"
        "max_attempts: 5\n"
        "maker_model: claude-sonnet-4-6\n"
        "checker_model: claude-haiku-4-5\n"
        "autonomy_tier: L1\n"
        "done_criteria:\n"
        "  - every number is grounded\n"
        "---\n\n"
        "## What this loop does\nresearch.\n",
        encoding="utf-8",
    )
    cfg = LoopConfig.from_loop_md(str(loop_md))
    assert cfg.name == "equity-demo"
    assert cfg.trigger_type == TriggerType.CRON
    assert cfg.schedule == "0 9 * * 1-5"
    assert cfg.max_attempts == 5
    assert cfg.autonomy_tier == AutonomyTier.L1
    assert cfg.done_criteria == ["every number is grounded"]
