"""GraphRAG-specific Opik hooks: the ``@opik_track`` decorator and post-response scoring.

Reuses ``agentx.observability.telemetry_enabled()`` for the same global kill-switch every other
tracing backend in this repo honours (``AGENTX_TELEMETRY=false`` / ``OTEL_SDK_DISABLED=true``), so
GraphRAG doesn't invent a second on/off switch. ``agentx.observability.opik_callbacks()`` (added
alongside this module) supplies the ``OpikTracer`` LangChain callback for the agent's LLM calls —
this module covers the two hooks that are GraphRAG-specific: per-function tracing and
post-response RAG-quality scoring.

Everything here is lazy and best-effort: Opik is an optional extra (``agentx-kit[opik]``); when
it's absent, misconfigured, or its scoring API doesn't match what this integration expects, calls
degrade to no-ops / ``None`` scores rather than raising — a broken eval integration should never
break the answer a user actually gets.
"""
from __future__ import annotations

import functools
import logging
from typing import Any, Callable, TypeVar

from ..observability import telemetry_enabled

logger = logging.getLogger(__name__)

F = TypeVar("F", bound=Callable[..., Any])


def opik_track(func: F | None = None, **track_kwargs: Any) -> Any:
    """``@opik.track`` when Opik is installed + enabled; a transparent passthrough otherwise.

    Usable bare (``@opik_track``) or called (``@opik_track(name="vector_retrieve")``), matching
    ``opik.track``'s own calling convention. Applied to ``retrieval.vector_retrieve`` /
    ``graph_retrieve`` / ``hybrid_retrieve`` so each is traced individually — "traces vector
    fetch, Cypher execution, and hybrid merge individually" per the design notes.
    """

    def _wrap(f: F) -> F:
        if not telemetry_enabled():
            return f
        try:
            import opik
        except ImportError:
            return f
        try:
            wrapped = opik.track(**track_kwargs)(f)
        except Exception as exc:  # noqa: BLE001 — a broken tracer must not break retrieval
            logger.warning("opik.track() setup failed for %s; running untracked. Error: %s", f.__name__, exc)
            return f
        return functools.wraps(f)(wrapped)

    if func is not None:
        return _wrap(func)
    return _wrap


_METRIC_NAMES = ("answer_relevance", "context_precision", "hallucination")


def score_answer(query: str, answer: str, context: str) -> dict[str, float | None]:
    """Score ``answer`` with Opik's LLM-as-a-judge RAG metrics (Answer Relevance, Context
    Precision, Hallucination) — "Post-response evaluation" per the design notes.

    Returns ``{"answer_relevance": ..., "context_precision": ..., "hallucination": ...}``. Any
    metric that fails to import, construct, or score (missing package, no judge-model
    credentials, an Opik API shape this integration doesn't expect) scores ``None`` individually
    rather than aborting the others or raising — this is best-effort observability, not a gate on
    whether the user gets an answer.
    """
    scores: dict[str, float | None] = dict.fromkeys(_METRIC_NAMES)
    if not telemetry_enabled():
        return scores

    try:
        from opik.evaluation.metrics import AnswerRelevance, ContextPrecision, Hallucination
    except ImportError:
        logger.debug("Opik not installed; skipping post-response scoring.")
        return scores

    metrics = {
        "answer_relevance": lambda: AnswerRelevance().score(input=query, output=answer, context=[context]),
        "context_precision": lambda: ContextPrecision().score(input=query, output=answer, context=[context]),
        "hallucination": lambda: Hallucination().score(input=query, output=answer, context=[context]),
    }
    for name, run in metrics.items():
        try:
            result = run()
            scores[name] = float(getattr(result, "value", result))
        except Exception as exc:  # noqa: BLE001 — one metric's failure must not affect the others
            logger.debug("Opik metric '%s' failed to score; recording None. Error: %s", name, exc)

    return scores
