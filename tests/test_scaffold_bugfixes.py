"""Regression tests for scaffolder bug fixes.

Covers five issues found in a build-path review:
  #1 extras never silently dropped (mistral + any-future-extra safety net)
  #2 agent-name collisions and empty agent lists are rejected at the spec level
  #3 invalid --yes enum values produce a clean CLI error, not a raw traceback
  #4 overwrite is crash-safe — a failed swap never destroys the existing project
  #5 --yes --agents is capped instead of unbounded
"""
from __future__ import annotations

from unittest import mock

import pytest
from typer.testing import CliRunner

from agentx.cli import _MAX_YES_AGENTS, app
from agentx.scaffold import AgentSpec, ProjectSpec, generate_project
from agentx.scaffold.generator import _extras

runner = CliRunner()


# --- #1: extras are never silently dropped --------------------------------- #
def test_mistral_provider_extra_is_emitted():
    """The `mistral` provider extra used to be missing from the order list."""
    spec = ProjectSpec(name="m", provider="mistral", create_venv=False)
    assert "mistral" in _extras(spec)


def test_unordered_extra_is_appended_not_dropped(monkeypatch):
    """A provider whose extra is absent from `order` is appended, not dropped."""
    import agentx.scaffold.generator as gen

    # Simulate a future provider extra that nobody added to the `order` list.
    from types import SimpleNamespace

    monkeypatch.setattr(gen, "get_spec", lambda provider: SimpleNamespace(extra="brandnewprovider"))
    out = _extras(ProjectSpec(name="m", provider="openai", create_venv=False))
    assert "brandnewprovider" in out  # safety-net tail-append kept it


def test_extras_output_is_deterministic():
    spec = ProjectSpec(name="m", provider="mistral", use_rag=True, use_mcp=True, create_venv=False)
    assert _extras(spec) == _extras(spec)


# --- #2: agent-name collisions + empty list -------------------------------- #
def test_colliding_agent_names_rejected():
    with pytest.raises(ValueError, match="collide"):
        ProjectSpec(
            name="p",
            agents=[AgentSpec(name="Research Bot"), AgentSpec(name="research-bot")],
        )


def test_empty_agents_rejected():
    with pytest.raises(ValueError, match="at least one agent"):
        ProjectSpec(name="p", agents=[])


def test_distinct_agent_names_still_ok():
    spec = ProjectSpec(name="p", agents=[AgentSpec(name="alpha"), AgentSpec(name="beta")])
    assert [a.name for a in spec.agents] == ["alpha", "beta"]


# --- #3: clean CLI errors for bad --yes enums ------------------------------ #
@pytest.mark.parametrize(
    "flag, value",
    [
        ("--framework", "langchain"),
        ("--agent-mode", "wizardry"),
        ("--memory", "eternal"),
        ("--orchestration", "anarchy"),
    ],
)
def test_invalid_yes_enum_is_clean_error(tmp_path, flag, value):
    result = runner.invoke(
        app,
        ["new", "-n", "x", "--yes", "--no-venv", "-o", str(tmp_path / "x"), flag, value],
    )
    assert result.exit_code != 0
    assert "Traceback" not in result.output


def test_invalid_mcp_tools_is_clean_error(tmp_path):
    result = runner.invoke(
        app,
        ["new", "-n", "x", "--yes", "--mcp", "--mcp-tools", "not_a_tool",
         "--no-venv", "-o", str(tmp_path / "x")],
    )
    assert result.exit_code != 0
    assert "Traceback" not in result.output


# --- #4: crash-safe overwrite ---------------------------------------------- #
def test_overwrite_failure_preserves_original(tmp_path):
    spec = ProjectSpec(name="ow", create_venv=False)
    target = tmp_path / "ow"
    generate_project(spec, target, overwrite=True)
    original = (target / "agentx.json").read_text()

    # Force the swap to fail after the existing target was renamed aside.
    with mock.patch(
        "agentx.scaffold.generator.shutil.move", side_effect=RuntimeError("boom")
    ):
        with pytest.raises(RuntimeError):
            generate_project(spec, target, overwrite=True)

    # The original project is intact, and no .bak- directory leaked.
    assert (target / "agentx.json").read_text() == original
    assert not [p for p in tmp_path.iterdir() if ".bak-" in p.name]


def test_overwrite_success_replaces_and_leaves_no_backup(tmp_path):
    target = tmp_path / "ow"
    generate_project(ProjectSpec(name="ow", create_venv=False), target, overwrite=True)
    generate_project(
        ProjectSpec(name="ow", provider="anthropic", create_venv=False),
        target,
        overwrite=True,
    )
    assert (target / "agentx.json").exists()
    assert not [p for p in tmp_path.iterdir() if ".bak-" in p.name]


# --- #5: agent-count cap in --yes mode ------------------------------------- #
def test_yes_agents_capped(tmp_path):
    result = runner.invoke(
        app,
        ["new", "-n", "z", "--yes", "--agents", str(_MAX_YES_AGENTS + 5000),
         "--no-venv", "-o", str(tmp_path / "z")],
    )
    assert result.exit_code == 0, result.output
    nodes = tmp_path / "z" / "src" / "z" / "nodes"
    distinct = [
        f for f in nodes.iterdir()
        if f.suffix == ".py" and f.name not in ("__init__.py", "supervisor.py")
    ]
    assert len(distinct) == _MAX_YES_AGENTS
