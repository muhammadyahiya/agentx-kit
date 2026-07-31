"""Tests for `agentx doctor` — environment diagnostics.

Every check takes injectable inputs (environ, a `which`, an `ollama_probe`), so
these run with no real subprocess, network, or global env mutation.
"""
from __future__ import annotations

import json

from typer.testing import CliRunner

from agentx.cli import app
from agentx.scaffold import doctor as D

runner = CliRunner()


def _manifest(tmp_path, **features_and_top):
    """Write a minimal agentx.json and return its project root."""
    features = features_and_top.pop("features", {})
    manifest = {
        "name": "demo", "framework": "langgraph", "provider": "openai",
        "agents": ["assistant"], "features": features, "extras": ["langgraph", "openai"],
    }
    manifest.update(features_and_top)
    (tmp_path / "agentx.json").write_text(json.dumps(manifest))
    return tmp_path


# --- individual checks ----------------------------------------------------- #
def test_check_python_in_range():
    assert D.check_python((3, 12)).level == "ok"


def test_check_python_out_of_range():
    f = D.check_python((3, 9))
    assert f.level == "error" and "range" in f.message and f.fix


def test_check_uv_present_and_absent():
    assert D.check_uv(which=lambda _: "/usr/bin/uv").level == "ok"
    f = D.check_uv(which=lambda _: None)
    assert f.level == "error" and "astral.sh/uv" in f.fix


def test_provider_env_missing_is_error():
    findings = D.check_provider_env({"provider": "openai"}, environ={})
    assert findings[0].level == "error"
    assert "OPENAI_API_KEY" in findings[0].message


def test_provider_env_present_is_ok():
    findings = D.check_provider_env({"provider": "openai"}, environ={"OPENAI_API_KEY": "sk-x"})
    assert findings[0].level == "ok"


def test_provider_env_blank_counts_as_missing():
    findings = D.check_provider_env({"provider": "openai"}, environ={"OPENAI_API_KEY": "   "})
    assert findings[0].level == "error"


def test_provider_env_local_provider_needs_no_key():
    findings = D.check_provider_env({"provider": "ollama"}, environ={})
    assert findings[0].level == "ok" and "local" in findings[0].message


def test_provider_env_unknown_provider():
    findings = D.check_provider_env({"provider": "nope"}, environ={})
    assert findings[0].level == "error"


def test_check_venv(tmp_path):
    assert D.check_venv(tmp_path)[0].level == "warning"
    (tmp_path / ".venv").mkdir()
    assert D.check_venv(tmp_path)[0].level == "ok"


def test_check_ollama_only_for_ollama_provider():
    assert D.check_ollama({"provider": "openai"}) == []


def test_check_ollama_reachable_and_not():
    up = D.check_ollama({"provider": "ollama"}, environ={}, probe=lambda _url: True)
    assert up[0].level == "ok"
    down = D.check_ollama({"provider": "ollama"}, environ={}, probe=lambda _url: False)
    assert down[0].level == "error" and "ollama serve" in down[0].fix


def test_check_ollama_uses_base_url_override():
    seen = {}
    def probe(url):
        seen["url"] = url
        return True
    D.check_ollama({"provider": "ollama"}, environ={"OLLAMA_BASE_URL": "http://x:9/"}, probe=probe)
    assert seen["url"] == "http://x:9/api/tags"


def test_check_mcp_npx(tmp_path):
    assert D.check_mcp_npx(tmp_path, which=lambda _: None) == []  # no mcp_servers.json
    (tmp_path / "mcp_servers.json").write_text('{"servers": {"x": {"command": "npx"}}}')
    warn = D.check_mcp_npx(tmp_path, which=lambda _: None)
    assert warn[0].level == "warning"
    ok = D.check_mcp_npx(tmp_path, which=lambda _: "/usr/bin/npx")
    assert ok[0].level == "ok"


def test_check_persistence_sqlite_writable(tmp_path):
    findings = D.check_persistence(tmp_path, {"features": {"persistence": "sqlite"}})
    assert findings[0].level == "ok"


def test_check_persistence_memory_is_noop(tmp_path):
    assert D.check_persistence(tmp_path, {"features": {"persistence": "memory"}}) == []


# --- orchestration --------------------------------------------------------- #
def test_run_doctor_no_project_env_only(tmp_path):
    report = D.run_doctor(tmp_path, environ={}, which=lambda _: "/usr/bin/uv")
    checks = {f.check for f in report.findings}
    assert "python" in checks and "uv" in checks
    assert any(f.check == "project" and f.level == "warning" for f in report.findings)


def test_run_doctor_full_project_missing_key(tmp_path):
    root = _manifest(tmp_path, features={"persistence": "memory"})
    report = D.run_doctor(root, environ={}, which=lambda _: "/usr/bin/uv")
    assert not report.ok  # missing OPENAI_API_KEY is an error
    assert report.errors >= 1


def test_run_doctor_full_project_healthy(tmp_path):
    root = _manifest(tmp_path)
    (root / ".venv").mkdir()
    report = D.run_doctor(
        root, environ={"OPENAI_API_KEY": "sk-x"}, which=lambda _: "/usr/bin/uv"
    )
    assert report.ok and report.errors == 0


def test_run_doctor_bad_manifest_json(tmp_path):
    (tmp_path / "agentx.json").write_text("{not valid")
    report = D.run_doctor(tmp_path, environ={}, which=lambda _: "/usr/bin/uv")
    assert not report.ok


# --- CLI ------------------------------------------------------------------- #
def test_cli_doctor_env_only_exits_zero(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, ["doctor"])
    assert result.exit_code == 0
    assert "python" in result.output


def test_cli_doctor_json(tmp_path):
    root = _manifest(tmp_path)
    result = runner.invoke(app, ["doctor", "-p", str(root), "--json"])
    payload = json.loads(result.output)
    assert "findings" in payload and "ok" in payload


def test_cli_doctor_error_exits_one(tmp_path, monkeypatch):
    root = _manifest(tmp_path)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    result = runner.invoke(app, ["doctor", "-p", str(root)])
    assert result.exit_code == 1
    assert "provider key" in result.output
