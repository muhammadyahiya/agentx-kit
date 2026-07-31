"""Tests for the `agentx loop` CLI group via Typer's CliRunner (no network)."""
from __future__ import annotations

from typer.testing import CliRunner

from agentx.loop.cli import loop_app

runner = CliRunner()


def test_loop_new_creates_project(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(loop_app, ["new", "--yes", "--pattern", "equity-research", "--name", "clidemo"])
    assert result.exit_code == 0
    assert (tmp_path / "clidemo" / "LOOP.md").exists()


def test_loop_new_rejects_bad_pattern(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(loop_app, ["new", "--yes", "--name", "x", "--pattern", "nope"])
    assert result.exit_code == 1


def test_loop_audit_and_deploy_and_cost(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    runner.invoke(loop_app, ["new", "--yes", "--pattern", "equity-research", "--name", "auditme"])
    monkeypatch.chdir(tmp_path / "auditme")

    audit = runner.invoke(loop_app, ["audit", "--suggest"])
    assert audit.exit_code == 0
    assert "Loop Readiness Audit" in audit.stdout

    cost = runner.invoke(loop_app, ["cost"])
    assert cost.exit_code == 0

    deploy = runner.invoke(loop_app, ["deploy", "--target", "github-actions"])
    assert deploy.exit_code == 0
    assert (tmp_path / "auditme" / ".github" / "workflows" / "loop.yml").exists()


def test_loop_status_and_logs_without_state_error(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert runner.invoke(loop_app, ["status"]).exit_code == 1
    assert runner.invoke(loop_app, ["logs"]).exit_code == 1


def test_loop_audit_outside_project_errors(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert runner.invoke(loop_app, ["audit"]).exit_code == 1


def test_loop_run_evidence_only(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("FINNHUB_API_KEY", raising=False)
    result = runner.invoke(loop_app, ["run", "--pattern", "equity-research", "--evidence", "--ticker", "AAPL"])
    assert result.exit_code == 0


def test_loop_status_shows_state(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    loop_dir = tmp_path / ".loop"
    loop_dir.mkdir()
    (loop_dir / "STATE.md").write_text("# Loop State — demo\n\nLast verdict: APPROVE")
    result = runner.invoke(loop_app, ["status"])
    assert result.exit_code == 0
    assert "APPROVE" in result.stdout


def test_loop_logs_shows_entries(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    loop_dir = tmp_path / ".loop"
    loop_dir.mkdir()
    (loop_dir / "run-log.jsonl").write_text(
        '{"ts":"2026-01-01T00:00:00","verdict":"APPROVE","score":95,"attempt":1,"tokens":1000,"subject":"AAPL"}\n'
    )
    result = runner.invoke(loop_app, ["logs", "--last", "5"])
    assert result.exit_code == 0
    assert "APPROVE" in result.stdout
