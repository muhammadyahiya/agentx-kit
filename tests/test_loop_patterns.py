"""Tests for agentx.loop patterns + runner — evidence mocked, no network/LLM."""
from __future__ import annotations

import json

from agentx.loop import Verdict
from agentx.loop.patterns import ci_sweeper, daily_triage, equity_research, get_pattern, pr_babysitter
from agentx.loop.runner import run_loop


class _FakeResp:
    def __init__(self, payload):
        self._b = json.dumps(payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return self._b


# ----- evidence degradation (no creds) -----

def test_equity_evidence_no_key(monkeypatch):
    monkeypatch.delenv("FINNHUB_API_KEY", raising=False)
    ev = equity_research.fetch_evidence("AAPL")
    assert ev["ok"] is False and "FINNHUB_API_KEY" in ev["error"]


def test_daily_triage_bad_repo():
    assert daily_triage.fetch_evidence("nope")["ok"] is False


def test_pr_babysitter_bad_subject():
    assert pr_babysitter.fetch_evidence("owner/repo")["ok"] is False  # missing #number


def test_ci_sweeper_bad_repo():
    assert ci_sweeper.fetch_evidence("")["ok"] is False


# ----- evidence happy path (mocked HTTP) -----

def test_equity_evidence_happy(monkeypatch):
    monkeypatch.setenv("FINNHUB_API_KEY", "k")

    def fake_urlopen(req, timeout=None):
        url = req.full_url
        if "quote" in url:
            return _FakeResp({"c": 189.5, "d": 1.2, "dp": 0.6, "h": 190.1, "l": 188.0, "o": 188.5, "pc": 188.3})
        return _FakeResp({"name": "Apple Inc", "exchange": "NASDAQ", "currency": "USD", "marketCapitalization": 2950000})

    monkeypatch.setattr("agentx.loop.patterns._common.urllib.request.urlopen", fake_urlopen)
    ev = equity_research.fetch_evidence("AAPL")
    assert ev["ok"] is True
    assert ev["current_price"] == 189.5
    assert ev["company"] == "Apple Inc"


def test_daily_triage_evidence_happy(monkeypatch):
    def fake_urlopen(req, timeout=None):
        return _FakeResp([
            {"number": 1, "title": "bug", "labels": [{"name": "bug"}], "assignee": None},
            {"number": 2, "title": "pr", "pull_request": {}, "labels": []},
        ])

    monkeypatch.setattr("agentx.loop.patterns._common.urllib.request.urlopen", fake_urlopen)
    ev = daily_triage.fetch_evidence("owner/repo")
    assert ev["ok"] is True
    assert ev["open_issue_count"] == 1  # the PR is excluded
    assert ev["issues"][0]["number"] == 1


# ----- runner: full loop over a pattern with mock maker/checker -----

def test_run_loop_over_pattern_mocked(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    engine = get_pattern("equity-research")()
    engine.maker(lambda evidence, plan, state: f"memo for {evidence.get('ticker')}")
    engine.checker(lambda output, evidence: Verdict(passed=True, score=96))

    # Patch the runner's builder to return our pre-wired engine.
    monkeypatch.setattr("agentx.loop.runner._build_engine", lambda *a, **k: engine)
    summary = run_loop(subjects=["AAPL"], pattern="equity-research")
    assert summary["approved"] == 1
    assert summary["results"][0]["passed"] is True


def test_run_loop_evidence_only(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("FINNHUB_API_KEY", raising=False)
    summary = run_loop(subjects=["AAPL"], pattern="equity-research", evidence_only=True)
    assert summary["mode"] == "evidence"
    assert summary["evidence"]["ok"] is False  # no key → diagnostic, but no crash


def test_run_loop_dry_run(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    summary = run_loop(subjects=["AAPL"], pattern="equity-research", dry_run=True)
    assert summary["mode"] == "dry-run"
