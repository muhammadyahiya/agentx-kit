"""Tests for agentx.loop.audit and agentx.loop.deploy."""
from __future__ import annotations

import pytest

from agentx.loop import AutonomyTier, LoopConfig, LoopEngine, Verdict
from agentx.loop.audit import estimate_cost, score_loop
from agentx.loop.deploy import emit_deploy


def test_score_loop_full_marks(tmp_path):
    cfg = LoopConfig(name="t", guardrails=["never delete prod"], schedule="0 9 * * *")
    engine = LoopEngine(cfg, state_root=tmp_path / ".loop")
    engine.evidence(lambda s: {})
    engine.on_escalate(lambda state, history: None)
    result = score_loop(engine)
    assert result["total"] == 14
    assert result["loop_ready"] is True


def test_score_loop_penalises_missing_evidence_and_escalation(tmp_path):
    cfg = LoopConfig(name="t")
    engine = LoopEngine(cfg, state_root=tmp_path / ".loop")
    result = score_loop(engine)
    names = {p["name"]: p["score"] for p in result["principles"]}
    assert names["Evidence grounding"] == 0
    assert names["Escalation path"] == 1
    assert result["suggestions"]


def test_score_loop_l3_without_guardrails_is_zero(tmp_path):
    cfg = LoopConfig(name="t", autonomy_tier=AutonomyTier.L3)
    engine = LoopEngine(cfg, state_root=tmp_path / ".loop")
    engine.evidence(lambda s: {})
    result = score_loop(engine)
    guard = next(p for p in result["principles"] if p["name"] == "Guardrails & autonomy")
    assert guard["score"] == 0


def test_estimate_cost():
    cfg = LoopConfig(name="t", max_attempts=3, max_tokens_per_run=90000)
    est = estimate_cost(cfg)
    assert est["budget_tokens"] == 90000
    assert est["expected_tokens_per_run"] <= 90000
    assert est["estimated_usd_per_run"] >= 0


@pytest.mark.parametrize("target,expect", [
    ("github-actions", "cron:"),
    ("cron", "crontab"),
    ("docker", "FROM python"),
])
def test_emit_deploy(target, expect):
    cfg = LoopConfig(name="t", schedule="0 9 * * *")
    result = emit_deploy(target, config=cfg, write=False)
    assert expect in result["content"]


def test_emit_deploy_writes_file(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cfg = LoopConfig(name="t")
    result = emit_deploy("github-actions", config=cfg, write=True)
    assert result["path"] and (tmp_path / ".github" / "workflows" / "loop.yml").exists()


def test_emit_deploy_unknown_target():
    with pytest.raises(ValueError):
        emit_deploy("k8s", config=LoopConfig(name="t"), write=False)


def test_verdict_from_engine_uses_gate_threshold(tmp_path):
    # A checker that reports score 85 with passed=False is still APPROVED by the gate
    # when min_verifier_score is 80 (the gate is authoritative).
    engine = LoopEngine(LoopConfig(name="t", min_verifier_score=80), state_root=tmp_path / ".loop")
    engine.evidence(lambda s: {})
    engine.maker(lambda e, p, s: "out")
    engine.checker(lambda o, e: Verdict(passed=False, score=85))
    verdict = engine.run_once("x")
    assert verdict.passed
