"""Tests for the sandboxed Python interpreter tool (agentx.tools.python_repl)."""
from __future__ import annotations

from agentx.tools.python_repl import run_python


def test_run_python_happy_path():
    result = run_python("print(1 + 1)")
    assert result["ok"] is True
    assert result["stdout"].strip() == "2"
    assert result["returncode"] == 0


def test_run_python_surfaces_nonzero_exit_without_raising():
    result = run_python("raise ValueError('boom')")
    assert result["ok"] is False
    assert result["returncode"] != 0
    assert "ValueError: boom" in result["stderr"]


def test_run_python_times_out():
    result = run_python("while True: pass", timeout=1.0)
    assert result["ok"] is False
    assert "timed out" in result["error"]


def test_run_python_strips_parent_environment(monkeypatch):
    monkeypatch.setenv("AGENTX_TEST_SECRET", "shouldnotbevisible")
    result = run_python("import os; print(repr(os.environ.get('AGENTX_TEST_SECRET')))")
    assert result["ok"] is True
    assert "shouldnotbevisible" not in result["stdout"]
    assert result["stdout"].strip() == "None"


def test_run_python_rejects_empty_code():
    result = run_python("")
    assert result["ok"] is False
