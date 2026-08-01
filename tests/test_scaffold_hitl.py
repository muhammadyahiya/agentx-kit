"""Tests for `--hitl` (human-in-the-loop approval gates).

Covers spec validation/scope guardrails, generated file wiring, and a real
LangGraph interrupt/resume round-trip against the *generated* graph/server code
(model + tools stubbed, no network/API key needed) — proving the feature is
runtime-correct, not just template-correct.
"""
from __future__ import annotations

import json
import py_compile
import sys

import pytest
from typer.testing import CliRunner

from agentx.cli import app
from agentx.scaffold import AgentSpec, ProjectSpec, generate_project

runner = CliRunner()


def _gen(tmp_path, **kw):
    kw.setdefault("create_venv", False)
    spec = ProjectSpec(name="hb", framework="langgraph", provider="openai", hitl=True, **kw)
    out = tmp_path / "hb"
    generate_project(spec, out, overwrite=True)
    return spec, out


def _pkg(out):
    return out / "src" / "hb"


# --- spec validation / scope guardrails ------------------------------------ #
def test_hitl_default_off():
    assert ProjectSpec(name="p").hitl is False


def test_hitl_single_agent_langgraph_chat_ok():
    spec = ProjectSpec(name="p", framework="langgraph", hitl=True)
    assert spec.hitl is True


def test_hitl_rejects_crewai():
    with pytest.raises(ValueError, match="framework='langgraph'"):
        ProjectSpec(name="p", framework="crewai", hitl=True)


def test_hitl_rejects_multi_agent():
    with pytest.raises(ValueError, match="single agent"):
        ProjectSpec(
            name="p", framework="langgraph", hitl=True,
            agents=[AgentSpec(name="a"), AgentSpec(name="b")],
        )


def test_hitl_rejects_deep_mode():
    with pytest.raises(ValueError, match="agent_mode='deep'"):
        ProjectSpec(name="p", framework="langgraph", hitl=True, agent_mode="deep")


def test_hitl_allows_autonomous_and_research_modes():
    for mode in ("autonomous", "research"):
        ProjectSpec(name="p", framework="langgraph", hitl=True, agent_mode=mode)  # no raise


# --- generated wiring -------------------------------------------------------- #
def test_hitl_generates_approvals_module(tmp_path):
    _spec, out = _gen(tmp_path)
    approvals = _pkg(out) / "libs" / "approvals.py"
    assert approvals.exists()
    py_compile.compile(str(approvals), doraise=True)
    assert "gated_tools_node" in approvals.read_text()


def test_hitl_off_does_not_generate_approvals_module(tmp_path):
    spec = ProjectSpec(name="hb", framework="langgraph", create_venv=False)
    out = tmp_path / "hb"
    generate_project(spec, out, overwrite=True)
    assert not (out / "src" / "hb" / "libs" / "approvals.py").exists()


def test_hitl_graph_uses_gated_tools_node(tmp_path):
    _spec, out = _gen(tmp_path)
    graph = (_pkg(out) / "graph.py").read_text()
    assert "gated_tools_node" in graph
    assert 'builder.add_node("tools", gated_tools_node)' in graph
    assert "ToolNode(list(get_tools()))" not in graph
    for fn in ("pending_approval", "apending_approval", "resume_text", "aresume_text"):
        assert f"def {fn}" in graph or f"async def {fn}" in graph


def test_hitl_off_graph_keeps_toolnode(tmp_path):
    spec = ProjectSpec(name="hb", framework="langgraph", create_venv=False)
    out = tmp_path / "hb"
    generate_project(spec, out, overwrite=True)
    graph = (_pkg(out) / "graph.py").read_text()
    assert "ToolNode(list(get_tools()))" in graph
    assert "gated_tools_node" not in graph


def test_hitl_specific_tools_rendered(tmp_path):
    _spec, out = _gen(tmp_path, hitl_tools=["dangerous_tool", "another_one"])
    approvals = (_pkg(out) / "libs" / "approvals.py").read_text()
    assert '"dangerous_tool"' in approvals
    assert '"another_one"' in approvals


def test_hitl_main_repl_has_approval_loop(tmp_path):
    _spec, out = _gen(tmp_path)
    main_py = (out / "src" / "hb" / "main.py").read_text()
    assert "pending_approval" in main_py
    assert "resume_text" in main_py
    py_compile.compile(str(out / "src" / "hb" / "main.py"), doraise=True)


def test_hitl_server_has_approval_endpoints(tmp_path):
    _spec, out = _gen(tmp_path, serve=True)
    server_py = (out / "src" / "hb" / "server.py").read_text()
    assert '"/sessions/{session_id}/approve"' in server_py
    assert '"/sessions/{session_id}/pending-approval"' in server_py
    py_compile.compile(str(out / "src" / "hb" / "server.py"), doraise=True)
    schemas = (out / "src" / "hb" / "schemas" / "__init__.py").read_text()
    assert "PendingApproval" in schemas and "ApprovalRequest" in schemas


def test_hitl_off_server_has_no_approval_endpoints(tmp_path):
    spec = ProjectSpec(name="hb", framework="langgraph", serve=True, create_venv=False)
    out = tmp_path / "hb"
    generate_project(spec, out, overwrite=True)
    server_py = (out / "src" / "hb" / "server.py").read_text()
    assert "/approve" not in server_py
    assert "pending-approval" not in server_py


def test_manifest_records_hitl(tmp_path):
    _spec, out = _gen(tmp_path, hitl_tools=["x"])
    manifest = json.loads((out / "agentx.json").read_text())
    assert manifest["features"]["hitl"] is True
    assert manifest["features"]["hitl_tools"] == ["x"]


def test_manifest_hitl_off_records_false_and_empty(tmp_path):
    spec = ProjectSpec(name="hb", framework="langgraph", create_venv=False)
    out = tmp_path / "hb"
    generate_project(spec, out, overwrite=True)
    manifest = json.loads((out / "agentx.json").read_text())
    assert manifest["features"]["hitl"] is False
    assert manifest["features"]["hitl_tools"] == []


# --- CLI --------------------------------------------------------------------- #
def test_cli_hitl_flag_generates_project(tmp_path):
    result = runner.invoke(
        app, ["new", "-n", "hb", "--yes", "--hitl", "--no-venv", "-o", str(tmp_path / "hb")]
    )
    assert result.exit_code == 0, result.output
    assert (tmp_path / "hb" / "src" / "hb" / "libs" / "approvals.py").exists()


def test_cli_hitl_multi_agent_clean_error(tmp_path):
    result = runner.invoke(
        app, ["new", "-n", "hb", "--yes", "--hitl", "--agents", "2", "--no-venv", "-o", str(tmp_path / "hb")]
    )
    assert result.exit_code != 0
    assert "Traceback" not in result.output


def test_cli_hitl_deep_mode_clean_error(tmp_path):
    result = runner.invoke(
        app,
        ["new", "-n", "hb", "--yes", "--hitl", "--agent-mode", "deep", "--no-venv", "-o", str(tmp_path / "hb")],
    )
    assert result.exit_code != 0
    assert "Traceback" not in result.output


def test_cli_hitl_crewai_clean_error(tmp_path):
    result = runner.invoke(
        app,
        ["new", "-n", "hb", "--yes", "--hitl", "--framework", "crewai", "--no-venv", "-o", str(tmp_path / "hb")],
    )
    assert result.exit_code != 0
    assert "Traceback" not in result.output


def test_cli_hitl_tools_flag(tmp_path):
    result = runner.invoke(
        app,
        ["new", "-n", "hb", "--yes", "--hitl", "--hitl-tools", "a,b",
         "--no-venv", "-o", str(tmp_path / "hb")],
    )
    assert result.exit_code == 0, result.output
    manifest = json.loads((tmp_path / "hb" / "agentx.json").read_text())
    assert manifest["features"]["hitl_tools"] == ["a", "b"]


# --- validate.py -------------------------------------------------------------- #
def test_validate_flags_hitl_on_multi_agent_manifest(tmp_path):
    from agentx.scaffold.validate import validate_manifest

    manifest = {
        "name": "x", "framework": "langgraph", "provider": "openai",
        "agents": ["a", "b"], "features": {"hitl": True}, "extras": [],
    }
    findings = validate_manifest(tmp_path, manifest)
    assert any(f.level == "error" and "hitl" in f.message for f in findings)


def test_validate_accepts_hitl_on_single_agent_manifest(tmp_path):
    from agentx.scaffold.validate import validate_manifest

    manifest = {
        "name": "x", "framework": "langgraph", "provider": "openai",
        "agents": ["a"], "features": {"hitl": True, "agent_mode": "chat"}, "extras": [],
    }
    findings = validate_manifest(tmp_path, manifest)
    assert not any("hitl" in f.message for f in findings if f.level == "error")


# --- real runtime interrupt/resume round-trip (the actual proof) ------------- #
@pytest.fixture
def hitl_project(tmp_path, monkeypatch):
    """Generate a --hitl project, stub its model + tools, import the real graph module."""
    _spec, out = _gen(tmp_path)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-fake")
    monkeypatch.syspath_prepend(str(out / "src"))
    for mod in list(sys.modules):
        if mod == "hb" or mod.startswith("hb."):
            del sys.modules[mod]

    from langchain_core.messages import AIMessage, ToolMessage

    class FakeModel:
        def __init__(self, *a, **k):
            pass

        async def ainvoke(self, messages):
            last = messages[-1]
            if isinstance(last, ToolMessage) or getattr(last, "type", None) == "tool":
                return AIMessage(content=f"done: {last.content}")
            return AIMessage(content="", tool_calls=[{"name": "web_search", "args": {"q": "x"}, "id": "c1"}])

    class FakeTool:
        name = "web_search"

        async def ainvoke(self, args):
            return "TOOL_EXECUTED"

    import hb.utils.llm as llm_mod
    monkeypatch.setattr(llm_mod, "build_model", lambda *a, **k: FakeModel())
    import hb.utils.tools as tools_mod
    monkeypatch.setattr(tools_mod, "get_tools", lambda: (FakeTool(),))
    import hb.libs.agent_factory as af
    monkeypatch.setattr(af, "get_tools", lambda: (FakeTool(),))
    import hb.libs.approvals as ap
    monkeypatch.setattr(ap, "get_tools", lambda: (FakeTool(),))

    import hb.graph as g

    yield g

    for mod in list(sys.modules):
        if mod == "hb" or mod.startswith("hb."):
            del sys.modules[mod]


def test_runtime_approve_executes_tool(hitl_project):
    import asyncio

    g = hitl_project

    async def run():
        r1 = await g.arun_text("go", thread_id="t-approve")
        assert r1 == ""  # paused
        pending = await g.apending_approval("t-approve")
        assert pending == {"tool": "web_search", "args": {"q": "x"}, "call_id": "c1"}

        reply = await g.aresume_text(True, thread_id="t-approve")
        assert "TOOL_EXECUTED" in reply
        assert await g.apending_approval("t-approve") is None

    asyncio.run(run())


def test_runtime_deny_blocks_tool_and_informs_agent(hitl_project):
    import asyncio

    g = hitl_project

    async def run():
        await g.arun_text("go", thread_id="t-deny")
        reply = await g.aresume_text(False, reason="not allowed", thread_id="t-deny")
        assert "TOOL_EXECUTED" not in reply
        assert "denied" in reply.lower()
        assert "not allowed" in reply

    asyncio.run(run())


def test_runtime_sync_wrappers(hitl_project):
    g = hitl_project
    g.run_text("go", thread_id="t-sync")
    pending = g.pending_approval("t-sync")
    assert pending is not None
    reply = g.resume_text(True, thread_id="t-sync")
    assert "TOOL_EXECUTED" in reply
