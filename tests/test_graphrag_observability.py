"""Tests for GraphRAG's Opik hooks (opik_track decorator, score_answer).

Opik is not installed in this environment (it's an optional extra), which lets the "not
installed" no-op path be tested directly. The "opik IS installed" path is tested by injecting a
fake `opik` package into ``sys.modules`` — the standard way to test an optional lazy-imported
dependency without actually installing it (mirrors how ``agentx.observability``'s own Langfuse
tests would need to, though this repo doesn't currently have one).
"""
from __future__ import annotations

import sys
import types

import pytest

from agentx.graphrag.observability import opik_track, score_answer


@pytest.fixture(autouse=True)
def _clean_opik_modules():
    """Remove any injected fake `opik*` modules after each test, real or fake."""
    removed = {name: sys.modules.pop(name) for name in list(sys.modules) if name == "opik" or name.startswith("opik.")}
    yield
    for name in list(sys.modules):
        if name == "opik" or name.startswith("opik."):
            del sys.modules[name]
    sys.modules.update(removed)


def _install_fake_opik(track_impl=None, metrics: dict | None = None) -> types.ModuleType:
    """Inject a fake `opik` package (+ `opik.evaluation.metrics`) into sys.modules."""
    opik_mod = types.ModuleType("opik")
    opik_mod.track = track_impl or (lambda **kw: (lambda f: f))

    eval_mod = types.ModuleType("opik.evaluation")
    metrics_mod = types.ModuleType("opik.evaluation.metrics")
    for name, cls in (metrics or {}).items():
        setattr(metrics_mod, name, cls)

    sys.modules["opik"] = opik_mod
    sys.modules["opik.evaluation"] = eval_mod
    sys.modules["opik.evaluation.metrics"] = metrics_mod
    return opik_mod


class _FakeMetricResult:
    def __init__(self, value: float) -> None:
        self.value = value


def _fake_metric_class(value: float | None = None, *, raises: bool = False):
    class _Metric:
        def score(self, **kwargs):
            if raises:
                raise RuntimeError("judge model unavailable")
            return _FakeMetricResult(value)

    return _Metric


class TestOpikTrackWithoutOpikInstalled:
    def test_bare_decorator_returns_function_unchanged(self) -> None:
        @opik_track
        def f(x: int) -> int:
            """doc."""
            return x + 1

        assert f(1) == 2
        assert f.__name__ == "f"

    def test_called_decorator_returns_function_unchanged(self) -> None:
        @opik_track(name="my_func")
        def g(x: int) -> int:
            return x * 2

        assert g(3) == 6
        assert g.__name__ == "g"


class TestOpikTrackWithOpikInstalled:
    def test_bare_decorator_delegates_to_opik_track(self) -> None:
        calls = []

        def fake_track(**kwargs):
            calls.append(kwargs)
            def _decorator(f):
                def _inner(*a, **kw):
                    return f(*a, **kw) + 100
                return _inner
            return _decorator

        _install_fake_opik(track_impl=fake_track)

        @opik_track
        def f(x: int) -> int:
            return x

        assert f(5) == 105
        assert calls == [{}]

    def test_called_decorator_passes_kwargs_to_opik_track(self) -> None:
        calls = []

        def fake_track(**kwargs):
            calls.append(kwargs)
            return lambda f: f

        _install_fake_opik(track_impl=fake_track)

        @opik_track(name="vector_retrieve")
        def f(x: int) -> int:
            return x

        assert f(7) == 7
        assert calls == [{"name": "vector_retrieve"}]

    def test_opik_track_construction_failure_degrades_to_untracked(self) -> None:
        def fake_track(**kwargs):
            raise RuntimeError("opik backend unreachable")

        _install_fake_opik(track_impl=fake_track)

        @opik_track(name="f")
        def f(x: int) -> int:
            return x + 1

        assert f(1) == 2  # falls back to the plain function rather than raising

    def test_telemetry_disabled_skips_opik_entirely(self, monkeypatch) -> None:
        monkeypatch.setenv("AGENTX_TELEMETRY", "false")
        calls = []
        _install_fake_opik(track_impl=lambda **kw: calls.append(kw) or (lambda f: f))

        @opik_track(name="f")
        def f(x: int) -> int:
            return x

        assert f(9) == 9
        assert calls == []  # opik.track was never even called


class TestScoreAnswerWithoutOpikInstalled:
    def test_returns_all_none(self) -> None:
        scores = score_answer("What is xenon?", "Xenon is a noble gas.", "Xenon is a noble gas.")

        assert scores == {"answer_relevance": None, "context_precision": None, "hallucination": None}


class TestScoreAnswerWithOpikInstalled:
    def test_returns_scores_from_each_metric(self) -> None:
        _install_fake_opik(metrics={
            "AnswerRelevance": _fake_metric_class(0.9),
            "ContextPrecision": _fake_metric_class(0.8),
            "Hallucination": _fake_metric_class(0.1),
        })

        scores = score_answer("q", "a", "context")

        assert scores == {"answer_relevance": 0.9, "context_precision": 0.8, "hallucination": 0.1}

    def test_one_metric_failing_does_not_affect_the_others(self) -> None:
        _install_fake_opik(metrics={
            "AnswerRelevance": _fake_metric_class(0.9),
            "ContextPrecision": _fake_metric_class(raises=True),
            "Hallucination": _fake_metric_class(0.2),
        })

        scores = score_answer("q", "a", "context")

        assert scores == {"answer_relevance": 0.9, "context_precision": None, "hallucination": 0.2}

    def test_telemetry_disabled_skips_scoring_entirely(self, monkeypatch) -> None:
        monkeypatch.setenv("AGENTX_TELEMETRY", "false")
        metric_cls = _fake_metric_class(0.9)
        _install_fake_opik(metrics={"AnswerRelevance": metric_cls, "ContextPrecision": metric_cls, "Hallucination": metric_cls})

        scores = score_answer("q", "a", "context")

        assert all(v is None for v in scores.values())
