"""Tests for the agentx.tools.mcp_server tool templates (web search, tts, knowledge, db)."""
import asyncio
import json
import sqlite3

import pytest

mcp_sdk = pytest.importorskip("mcp", reason="MCP SDK not installed (pip install 'agentx-kit[connector]')")

from agentx.tools.mcp_server import (  # noqa: E402
    AVAILABLE_MCP_TOOLS,
    build_mcp_server,
    register_calculator,
    register_database,
    register_knowledge_research,
    register_python_interpreter,
)


def _tool_names(mcp) -> set[str]:
    import asyncio

    async def _list():
        tools = await mcp.list_tools()
        return {t.name for t in tools}

    return asyncio.run(_list())


def test_build_mcp_server_registers_selected_tools():
    mcp = build_mcp_server(name="t", tools=["web_search"])
    assert _tool_names(mcp) == {"web_search", "fetch_url"}


def test_build_mcp_server_rejects_unknown_tool():
    with pytest.raises(ValueError):
        build_mcp_server(tools=["not-a-tool"])


def test_build_mcp_server_all_tools_registers_everything():
    mcp = build_mcp_server(name="t", tools=list(AVAILABLE_MCP_TOOLS))
    names = _tool_names(mcp)
    for expected in (
        "web_search", "fetch_url", "text_to_speech", "knowledge_search", "run_sql", "list_tables",
        "calculate", "get_weather", "run_python",
        "jira_search_issues", "jira_get", "jira_create",
        "sap_query", "crm_search", "crm_create_contact_tool",
    ):
        assert expected in names


def _call(mcp, name, args):
    result = asyncio.run(mcp.call_tool(name, args))
    content = result[0] if isinstance(result, tuple) else result
    return content[0].text


def test_database_tool_rejects_write_queries(tmp_path):
    db_path = tmp_path / "t.db"
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE items(id INTEGER PRIMARY KEY, name TEXT)")
    conn.execute("INSERT INTO items(name) VALUES ('widget')")
    conn.commit()
    conn.close()

    from mcp.server.fastmcp import FastMCP

    mcp = FastMCP("db-test")
    register_database(mcp, db_path=db_path)

    ok_result = json.loads(_call(mcp, "run_sql", {"query": "SELECT * FROM items"}))
    assert ok_result["ok"] is True
    assert ok_result["rows"] == [{"id": 1, "name": "widget"}]

    rejected = json.loads(_call(mcp, "run_sql", {"query": "DROP TABLE items"}))
    assert rejected["ok"] is False

    tables = _call(mcp, "list_tables", {})
    assert "items" in tables


def test_knowledge_search_finds_matching_paragraph(tmp_path):
    docs = tmp_path / "knowledge"
    docs.mkdir()
    (docs / "policy.md").write_text(
        "# Refunds\n\nCustomers get a refund within 30 days of purchase.\n\n"
        "# Shipping\n\nOrders ship within two business days.\n"
    )

    from mcp.server.fastmcp import FastMCP

    mcp = FastMCP("kb-test")
    register_knowledge_research(mcp, root=docs)

    text = _call(mcp, "knowledge_search", {"query": "refund", "top_k": 3})
    assert "refund" in text.lower()


def test_knowledge_search_empty_dir_returns_message(tmp_path):
    from mcp.server.fastmcp import FastMCP

    mcp = FastMCP("kb-empty")
    register_knowledge_research(mcp, root=tmp_path / "does-not-exist")

    text = _call(mcp, "knowledge_search", {"query": "anything", "top_k": 3})
    assert "No documents found" in text


def test_database_tool_db_url_sqlalchemy_backend(tmp_path):
    pytest.importorskip("sqlalchemy", reason="SQLAlchemy not installed (pip install 'agentx-kit[sql]')")

    db_path = tmp_path / "t.db"
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE items(id INTEGER PRIMARY KEY, name TEXT)")
    conn.execute("INSERT INTO items(name) VALUES ('widget')")
    conn.commit()
    conn.close()

    from mcp.server.fastmcp import FastMCP

    mcp = FastMCP("db-url-test")
    register_database(mcp, db_url=f"sqlite:///{db_path}")

    ok_result = json.loads(_call(mcp, "run_sql", {"query": "SELECT * FROM items"}))
    assert ok_result["ok"] is True
    assert ok_result["rows"] == [{"id": 1, "name": "widget"}]

    stacked = json.loads(_call(mcp, "run_sql", {"query": "SELECT 1; DROP TABLE items"}))
    assert stacked["ok"] is False

    tables = _call(mcp, "list_tables", {})
    assert "items" in tables


def test_calculator_tool_evaluates_and_rejects():
    from mcp.server.fastmcp import FastMCP

    mcp = FastMCP("calc-test")
    register_calculator(mcp)

    ok = json.loads(_call(mcp, "calculate", {"expression": "2 + 3 * 4"}))
    assert ok == {"ok": True, "result": 14}

    bad = json.loads(_call(mcp, "calculate", {"expression": "__import__('os')"}))
    assert bad["ok"] is False


def test_python_interpreter_tool_runs_code():
    from mcp.server.fastmcp import FastMCP

    mcp = FastMCP("py-test")
    register_python_interpreter(mcp, timeout=5.0)

    result = json.loads(_call(mcp, "run_python", {"code": "print(2 + 2)"}))
    assert result["ok"] is True
    assert result["stdout"].strip() == "4"
