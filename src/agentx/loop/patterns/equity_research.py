"""Flagship pattern: equity research — a verified memo grounded in market evidence.

Evidence comes from Finnhub (quote + company profile), read with a
``FINNHUB_API_KEY``. Without a key the evidence degrades to a diagnostic dict so
the loop still runs (and the checker will correctly refuse to approve a memo
built on no evidence). On APPROVE the memo is published to
``artifacts/{TICKER}_{DATE}.md``.

This is modelled on the ``muhammadyahiya/loop-engineering`` reference loop.
"""
from __future__ import annotations

import os

from ..config import LoopConfig
from ..engine import LoopEngine
from ._common import http_get_json, publish_artifact

_FINNHUB = "https://finnhub.io/api/v1"


def fetch_evidence(ticker: str | None) -> dict:
    """Gather structured market evidence for ``ticker`` from Finnhub.

    Returns a table of only the numbers the memo may cite. A field absent here
    is, by definition, a hallucination if it appears in the memo.
    """
    if not ticker:
        return {"ok": False, "error": "no ticker provided"}
    key = os.environ.get("FINNHUB_API_KEY", "")
    if not key:
        return {"ok": False, "error": "FINNHUB_API_KEY not set — cannot gather evidence", "ticker": ticker}

    quote = http_get_json(f"{_FINNHUB}/quote?symbol={ticker}&token={key}")
    profile = http_get_json(f"{_FINNHUB}/stock/profile2?symbol={ticker}&token={key}")
    if not quote["ok"]:
        return {"ok": False, "error": quote["error"], "ticker": ticker}

    q = quote["data"]
    p = profile.get("data", {}) if profile["ok"] else {}
    return {
        "ok": True,
        "ticker": ticker,
        "company": p.get("name"),
        "exchange": p.get("exchange"),
        "currency": p.get("currency"),
        "market_cap": p.get("marketCapitalization"),
        "current_price": q.get("c"),
        "change": q.get("d"),
        "percent_change": q.get("dp"),
        "high_today": q.get("h"),
        "low_today": q.get("l"),
        "open": q.get("o"),
        "previous_close": q.get("pc"),
    }


def build_engine(config: LoopConfig | None = None, **cfg_kwargs) -> LoopEngine:
    """Return a ``LoopEngine`` wired for equity research (evidence + publish-on-approve)."""
    if config is None:
        config = LoopConfig(
            name="equity-research",
            purpose="Produce a verified equity memo grounded strictly in market evidence.",
            done_criteria=[
                "every number in the memo is present in the evidence table",
                "no fabricated statistics or citations",
                "confidence is hedged when material uncertainty exists",
            ],
            **cfg_kwargs,
        )
    engine = LoopEngine(config)
    engine.evidence(fetch_evidence)

    @engine.on_approve
    def _publish(output, verdict, state):
        return publish_artifact(state.get("current_subject") or "memo", output)

    return engine
