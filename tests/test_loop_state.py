"""Tests for agentx.loop.state — persistence across a simulated restart."""
from __future__ import annotations

from agentx.loop.state import StateManager
from agentx.loop.verify import Verdict


def test_state_persists_and_reloads(tmp_path):
    sm = StateManager("demo", root=tmp_path / ".loop")
    assert sm.load() == {}

    sm.update("AAPL", Verdict(passed=True, score=95, attempt=2, tokens_used=1200), tokens=1200)

    # Simulate a process restart: a fresh manager over the same root.
    sm2 = StateManager("demo", root=tmp_path / ".loop")
    state = sm2.load()
    assert state["last_run"]["subject"] == "AAPL"
    assert state["last_run"]["verdict"] == "APPROVE"
    assert state["last_run"]["score"] == 95
    assert len(state["runs"]) == 1


def test_state_files_written(tmp_path):
    sm = StateManager("demo", root=tmp_path / ".loop")
    sm.update("MSFT", Verdict(passed=False, score=30, attempt=3, violations=["fabricated 63%"]), tokens=900)
    assert (tmp_path / ".loop" / "STATE.json").exists()
    assert (tmp_path / ".loop" / "STATE.md").exists()
    assert (tmp_path / ".loop" / "run-log.jsonl").exists()
    md = (tmp_path / ".loop" / "STATE.md").read_text()
    assert "REJECT" in md and "MSFT" in md


def test_history_appends(tmp_path):
    sm = StateManager("demo", root=tmp_path / ".loop")
    for i in range(3):
        sm.update(f"T{i}", Verdict(passed=True, score=90), tokens=100)
    hist = sm.history(10)
    assert len(hist) == 3
    assert [h["subject"] for h in hist] == ["T0", "T1", "T2"]
