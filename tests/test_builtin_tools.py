"""Tests for the plain (non-MCP) built-in tools: calculate, get_weather."""
from __future__ import annotations

import json

from agentx.tools.builtin import calculate, get_weather


# ----- calculate -----

def test_calculate_basic_arithmetic():
    assert calculate("2 + 3 * 4") == {"ok": True, "result": 14}


def test_calculate_allowed_functions():
    result = calculate("sqrt(16) + pow(2, 3)")
    assert result == {"ok": True, "result": 12.0}


def test_calculate_rejects_empty_or_non_string():
    assert calculate("")["ok"] is False
    assert calculate(None)["ok"] is False  # type: ignore[arg-type]


def test_calculate_rejects_dunder_import():
    result = calculate('__import__("os").system("echo pwned")')
    assert result["ok"] is False


def test_calculate_rejects_attribute_access():
    result = calculate("(1).__class__")
    assert result["ok"] is False


def test_calculate_rejects_disallowed_function():
    result = calculate("open('/etc/passwd')")
    assert result["ok"] is False


def test_calculate_rejects_non_numeric_constants():
    assert calculate("True + 1")["ok"] is False
    assert calculate("'a' + 'b'")["ok"] is False


def test_calculate_division_by_zero():
    assert calculate("1 / 0") == {"ok": False, "error": "division by zero"}


def test_calculate_rejects_oversized_power_tower():
    result = calculate("2**2**2**2**2")
    assert result["ok"] is False


def test_calculate_syntax_error():
    assert calculate("2 +* 3")["ok"] is False


# ----- get_weather -----

class _FakeResponse:
    def __init__(self, payload: dict):
        self._body = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False

    def read(self):
        return self._body


def test_get_weather_happy_path(monkeypatch):
    calls = []

    def fake_urlopen(url, timeout=None):
        calls.append(url)
        if "geocoding-api" in url:
            return _FakeResponse({
                "results": [{"name": "Berlin", "country": "Germany", "latitude": 52.5, "longitude": 13.4}],
            })
        return _FakeResponse({
            "current_weather": {"temperature": 10.0, "windspeed": 5.0, "weathercode": 1, "time": "2024-01-01T00:00"},
        })

    monkeypatch.setattr("agentx.tools.builtin.urllib.request.urlopen", fake_urlopen)

    result = get_weather("Berlin")
    assert result["ok"] is True
    assert result["temperature_c"] == 10.0
    assert result["location"] == "Berlin"
    assert len(calls) == 2


def test_get_weather_no_location_found(monkeypatch):
    def fake_urlopen(url, timeout=None):
        return _FakeResponse({"results": []})

    monkeypatch.setattr("agentx.tools.builtin.urllib.request.urlopen", fake_urlopen)

    result = get_weather("Nowhereville")
    assert result["ok"] is False
    assert "no location found" in result["error"]


def test_get_weather_rejects_empty_location():
    result = get_weather("")
    assert result["ok"] is False
