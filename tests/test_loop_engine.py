"""Tests for agentx.loop.engine — the gate outcomes, with mock maker/checker (no network)."""
from __future__ import annotations

from agentx.loop import LoopConfig, LoopEngine, Verdict


def _engine(tmp_path, **cfg_kwargs):
    cfg = LoopConfig(name="t", **cfg_kwargs)
    return LoopEngine(cfg, state_root=tmp_path / ".loop")


def test_loop_approve(tmp_path):
    engine = _engine(tmp_path)
    engine.evidence(lambda subject: {"price": 100})

    @engine.maker
    def make(evidence, plan, state):
        return f"memo: price is {evidence['price']}"

    @engine.checker
    def check(output, evidence):
        return Verdict(passed=True, score=95)

    verdict = engine.run_once("AAPL")
    assert verdict.passed
    assert verdict.score == 95
    assert verdict.attempt == 1


def test_loop_reject_then_approve(tmp_path):
    engine = _engine(tmp_path)
    engine.evidence(lambda subject: {"high": 555.45})
    scores = iter([30, 92])

    calls = []

    @engine.maker
    def make(evidence, plan, state):
        calls.append(1)
        return "memo"

    @engine.checker
    def check(output, evidence):
        s = next(scores)
        return Verdict(passed=False, score=s, violations=[] if s >= 80 else ["labeled intraday high as 52wk high"])

    verdict = engine.run_once("MSFT")
    assert verdict.passed
    assert verdict.attempt == 2
    assert len(calls) == 2


def test_loop_exhaust_escalates(tmp_path):
    engine = _engine(tmp_path, max_attempts=3)
    engine.evidence(lambda subject: {})
    escalated = []

    engine.maker(lambda evidence, plan, state: "memo")
    engine.checker(lambda output, evidence: Verdict(passed=False, score=20, violations=["fabricated"]))
    engine.on_escalate(lambda state, history: escalated.append((state, history)))

    verdict = engine.run_once("AAPL")
    assert not verdict.passed
    assert verdict.attempt == 3
    assert escalated, "escalation must fire on exhaustion"


def test_on_approve_fires(tmp_path):
    engine = _engine(tmp_path)
    engine.evidence(lambda subject: {})
    published = []
    engine.maker(lambda evidence, plan, state: "final memo")
    engine.checker(lambda output, evidence: Verdict(passed=True, score=100))
    engine.on_approve(lambda output, verdict, state: published.append(output))

    engine.run_once("AAPL")
    assert published == ["final memo"]


def test_budget_brake_halts_before_max_attempts(tmp_path):
    engine = _engine(tmp_path, max_attempts=5, max_tokens_per_run=1000, pause_at_budget_pct=50)
    engine.evidence(lambda subject: {})
    calls = []

    @engine.maker
    def make(evidence, plan, state):
        calls.append(1)
        return "memo"

    @engine.checker
    def check(output, evidence):
        # Each attempt burns 400 tokens; ceiling is 50% of 1000 = 500.
        return Verdict(passed=False, score=10, tokens_used=400)

    engine.run_once("AAPL")
    # Attempt 1 (0<500) and attempt 2 (400<500) run; before attempt 3, 800>=500 → brake.
    assert len(calls) == 2


def test_state_written_after_run(tmp_path):
    engine = _engine(tmp_path)
    engine.evidence(lambda subject: {})
    engine.maker(lambda evidence, plan, state: "memo")
    engine.checker(lambda output, evidence: Verdict(passed=True, score=90))
    engine.run_once("AAPL")
    assert (tmp_path / ".loop" / "STATE.json").exists()
    assert engine.state.load()["last_run"]["verdict"] == "APPROVE"
