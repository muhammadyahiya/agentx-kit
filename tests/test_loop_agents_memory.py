"""Tests for agentx.loop.agents helpers + memory + remaining pattern evidence."""
from __future__ import annotations

import json

from agentx.loop import LoopConfig
from agentx.loop.agents import CheckerAgent, CheckerResult, MakerAgent, TriageAgent, load_prompt
from agentx.loop.memory import MemoryManager
from agentx.loop.patterns import ci_sweeper, goal_driven, pr_babysitter


class _FakeResp:
    def __init__(self, payload):
        self._b = json.dumps(payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return self._b


# ----- prompts -----

def test_load_prompt_packaged_default():
    assert "TRIAGE" in load_prompt("triage")
    assert "VERIFIER" in load_prompt("checker")


def test_load_prompt_override(tmp_path):
    (tmp_path / "maker.md").write_text("CUSTOM MAKER PROMPT")
    assert load_prompt("maker", tmp_path) == "CUSTOM MAKER PROMPT"
    # Falls back to packaged when the file is absent in the override dir.
    assert "IMPLEMENTER" in load_prompt("maker", tmp_path / "nonexistent")


# ----- memory -----

def test_memory_compacts():
    mem = MemoryManager(max_chars=60)
    for i in range(20):
        mem.add_verdict(f"S{i}", "REJECT", 10, [f"violation {i}"])
    rendered = mem.render()
    assert "elided" in rendered
    assert len(mem) == 20


def test_memory_none_strategy():
    mem = MemoryManager(strategy="none")
    mem.add("x")
    assert mem.render() == ""


# ----- agents with mocked models -----

def test_maker_agent_make(monkeypatch):
    class _LLM:
        def invoke(self, msgs, config=None):
            class R:
                content = "grounded memo"
                usage_metadata = {"total_tokens": 42}
            return R()

    monkeypatch.setattr("agentx.providers.get_chat_model", lambda *a, **k: _LLM())
    agent = MakerAgent(LoopConfig(name="t"))
    text, tokens = agent.make({"price": 100}, "plan", violations=["fix x"])
    assert text == "grounded memo"
    assert tokens == 42


def test_checker_agent_check_maps_to_verdict(monkeypatch):
    class _LLM:
        def invoke(self, msgs, config=None):
            return CheckerResult(score=90, passed=True, violations=[])

    monkeypatch.setattr("agentx.structured.structured_model", lambda *a, **k: _LLM())
    agent = CheckerAgent(LoopConfig(name="t", min_verifier_score=80))
    verdict = agent.check("output", {"price": 100}, attempt=2)
    assert verdict.passed is True
    assert verdict.score == 90
    assert verdict.attempt == 2


def test_checker_gate_overrides_self_reported_pass(monkeypatch):
    class _LLM:
        def invoke(self, msgs, config=None):
            # Model claims passed=True but score is below the threshold.
            return CheckerResult(score=50, passed=True, violations=["weak"])

    monkeypatch.setattr("agentx.structured.structured_model", lambda *a, **k: _LLM())
    agent = CheckerAgent(LoopConfig(name="t", min_verifier_score=80))
    verdict = agent.check("output", {}, attempt=1)
    assert verdict.passed is False  # gate is authoritative


def test_triage_agent_plan(monkeypatch):
    class _LLM:
        def invoke(self, msgs, config=None):
            class R:
                content = "1. cover price\n2. watch 52wk"
                usage_metadata = {"total_tokens": 12}
            return R()

    monkeypatch.setattr("agentx.providers.get_chat_model", lambda *a, **k: _LLM())
    plan, tokens = TriageAgent(LoopConfig(name="t")).plan({"price": 1}, {})
    assert "cover price" in plan


# ----- remaining pattern evidence (mocked HTTP) -----

def test_ci_sweeper_evidence_happy(monkeypatch):
    def fake_urlopen(req, timeout=None):
        return _FakeResp({"workflow_runs": [
            {"id": 1, "name": "ci", "status": "completed", "conclusion": "failure", "head_branch": "main", "event": "push"},
            {"id": 2, "name": "ci", "status": "completed", "conclusion": "success", "head_branch": "main", "event": "push"},
        ]})

    monkeypatch.setattr("agentx.loop.patterns._common.urllib.request.urlopen", fake_urlopen)
    ev = ci_sweeper.fetch_evidence("owner/repo")
    assert ev["ok"] is True
    assert len(ev["failures"]) == 1


def test_pr_babysitter_evidence_happy(monkeypatch):
    def fake_urlopen(req, timeout=None):
        if req.full_url.endswith("/files?per_page=50"):
            return _FakeResp([{"filename": "a.py", "status": "modified", "additions": 3, "deletions": 1}])
        return _FakeResp({"title": "Fix bug", "state": "open", "additions": 3, "deletions": 1})

    monkeypatch.setattr("agentx.loop.patterns._common.urllib.request.urlopen", fake_urlopen)
    ev = pr_babysitter.fetch_evidence("owner/repo#42")
    assert ev["ok"] is True
    assert ev["changed_files"][0]["filename"] == "a.py"


def test_goal_driven_build_engine():
    engine = goal_driven.build_engine("ship the feature", ["tests pass", "docs updated"])
    assert engine.config.name == "goal-driven"
    assert engine._evidence is not None
    ev = engine._evidence("x")
    assert ev["done_criteria"] == ["tests pass", "docs updated"]
