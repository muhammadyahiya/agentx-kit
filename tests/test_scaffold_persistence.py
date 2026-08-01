"""Tests for the `--persistence` (durable checkpointer) scaffold option.

Covers spec wiring, extras, the generated checkpointer factory, config/env,
the manifest, and the CLI flag. A real SQLite checkpoint round-trip is exercised
only when ``langgraph-checkpoint-sqlite`` happens to be importable (it is not a
test dependency), so the suite passes with just langgraph-core installed.
"""
from __future__ import annotations

import json
import py_compile

import pytest
from typer.testing import CliRunner

from agentx.cli import app
from agentx.scaffold import ProjectSpec, generate_project
from agentx.scaffold.generator import _extras

runner = CliRunner()


def _gen(tmp_path, **kw):
    kw.setdefault("create_venv", False)
    spec = ProjectSpec(name="pers", framework="langgraph", provider="openai", **kw)
    out = tmp_path / "pers"
    generate_project(spec, out, overwrite=True)
    return spec, out


def _pkg(out):
    return out / "src" / "pers"


# --- defaults + spec ------------------------------------------------------- #
def test_default_persistence_is_memory():
    assert ProjectSpec(name="p").persistence == "memory"
    assert ProjectSpec(name="p").durable is False
    assert ProjectSpec(name="p", persistence="sqlite").durable is True


def test_invalid_persistence_rejected():
    with pytest.raises(ValueError):
        ProjectSpec(name="p", persistence="redis")


# --- generated factory ----------------------------------------------------- #
@pytest.mark.parametrize(
    "backend, saver",
    [("memory", "MemorySaver"), ("sqlite", "SqliteSaver"), ("postgres", "PostgresSaver")],
)
def test_checkpointer_factory_wires_backend(tmp_path, backend, saver):
    _spec, out = _gen(tmp_path, persistence=backend)
    factory = (_pkg(out) / "libs" / "checkpointer.py").read_text()
    assert "def get_checkpointer" in factory
    assert saver in factory
    py_compile.compile(str(_pkg(out) / "libs" / "checkpointer.py"), doraise=True)


def test_graph_uses_factory_not_inline_memorysaver(tmp_path):
    _spec, out = _gen(tmp_path, persistence="sqlite")
    graph = (_pkg(out) / "graph.py").read_text()
    assert "get_checkpointer()" in graph
    assert "MemorySaver()" not in graph  # no inline saver anywhere now


@pytest.mark.parametrize("orchestration", ["supervisor", "sequential", "parallel"])
def test_multi_agent_graphs_still_compile_with_sqlite(tmp_path, orchestration):
    from agentx.scaffold import AgentSpec

    spec = ProjectSpec(
        name="pers", framework="langgraph", provider="openai", persistence="sqlite",
        orchestration=orchestration,
        agents=[AgentSpec(name="a1"), AgentSpec(name="a2")], create_venv=False,
    )
    out = tmp_path / "pers"
    generate_project(spec, out, overwrite=True)
    for p in (_pkg(out)).rglob("*.py"):
        py_compile.compile(str(p), doraise=True)


# --- extras / config / env / manifest -------------------------------------- #
def test_sqlite_adds_extra():
    spec = ProjectSpec(name="p", framework="langgraph", persistence="sqlite", create_venv=False)
    assert "checkpoint-sqlite" in _extras(spec)


def test_postgres_adds_extra():
    spec = ProjectSpec(name="p", framework="langgraph", persistence="postgres", create_venv=False)
    assert "checkpoint-postgres" in _extras(spec)


def test_memory_adds_no_checkpoint_extra():
    spec = ProjectSpec(name="p", framework="langgraph", persistence="memory", create_venv=False)
    assert not any(e.startswith("checkpoint-") for e in _extras(spec))


def test_crewai_never_gets_checkpoint_extra():
    # persistence is a LangGraph concept; CrewAI must not pull in a saver.
    spec = ProjectSpec(name="p", framework="crewai", persistence="sqlite", create_venv=False)
    assert not any(e.startswith("checkpoint-") for e in _extras(spec))


def test_sqlite_config_and_env(tmp_path):
    _spec, out = _gen(tmp_path, persistence="sqlite")
    assert "checkpoint_db" in (_pkg(out) / "config.py").read_text()
    assert "AGENTX_CHECKPOINT_DB" in (out / ".env.example").read_text()


def test_postgres_config_and_env(tmp_path):
    _spec, out = _gen(tmp_path, persistence="postgres")
    assert "checkpoint_postgres_url" in (_pkg(out) / "config.py").read_text()
    assert "AGENTX_CHECKPOINT_POSTGRES_URL" in (out / ".env.example").read_text()


def test_manifest_records_persistence(tmp_path):
    _spec, out = _gen(tmp_path, persistence="sqlite")
    manifest = json.loads((out / "agentx.json").read_text())
    assert manifest["features"]["persistence"] == "sqlite"


# --- CLI ------------------------------------------------------------------- #
def test_cli_persistence_flag(tmp_path):
    result = runner.invoke(
        app,
        ["new", "-n", "durable", "--yes", "--persistence", "sqlite",
         "--no-venv", "-o", str(tmp_path / "durable")],
    )
    assert result.exit_code == 0, result.output
    manifest = json.loads((tmp_path / "durable" / "agentx.json").read_text())
    assert manifest["features"]["persistence"] == "sqlite"


def test_cli_invalid_persistence_clean_error(tmp_path):
    result = runner.invoke(
        app,
        ["new", "-n", "x", "--yes", "--persistence", "redis",
         "--no-venv", "-o", str(tmp_path / "x")],
    )
    assert result.exit_code != 0
    assert "Traceback" not in result.output


# --- runtime round-trip (only if the saver package is installed) ----------- #
def test_generated_sqlite_checkpointer_persists(tmp_path, monkeypatch):
    pytest.importorskip("langgraph.checkpoint.sqlite")
    import importlib
    import sys

    _spec, out = _gen(tmp_path, persistence="sqlite")
    monkeypatch.setenv("AGENTX_CHECKPOINT_DB", str(tmp_path / "cp.sqlite"))
    monkeypatch.syspath_prepend(str(out / "src"))
    for mod in [m for m in sys.modules if m == "pers" or m.startswith("pers.")]:
        del sys.modules[mod]

    ck = importlib.import_module("pers.libs.checkpointer")
    try:
        saver = ck.get_checkpointer()
        assert type(saver).__name__ == "SqliteSaver"
        from langgraph.checkpoint.base import empty_checkpoint

        cfg = {"configurable": {"thread_id": "t1", "checkpoint_ns": ""}}
        chk = empty_checkpoint()
        saved = saver.put(cfg, chk, {}, {})
        got = saver.get_tuple(saved)
        assert got is not None and got.checkpoint["id"] == chk["id"]
        assert (tmp_path / "cp.sqlite").exists()
    finally:
        ck.get_checkpointer.cache_clear()
        for mod in [m for m in sys.modules if m == "pers" or m.startswith("pers.")]:
            del sys.modules[mod]
