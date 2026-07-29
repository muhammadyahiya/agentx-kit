# MCP tool templates (web search · TTS · knowledge research · SQL · calculator · weather · Python · Jira · SAP · CRM)

AgentX-Kit ships ready-made **MCP server tools**, importable directly — no generated project
required:

```bash
pip install "agentx-kit[connector,voice,sql]"
```

```python
from agentx.tools.mcp_server import build_mcp_server

mcp = build_mcp_server(
    name="my-tools",
    tools=["web_search", "tts", "knowledge_research", "database", "calculator", "weather"],  # pick any subset
    knowledge_root="./knowledge",   # scanned by knowledge_research (md/txt/pdf/docx/csv/xlsx)
    db_path="./data.db",            # queried (read-only) by database, unless db_url is set
    db_url=None,                    # SQLAlchemy connection string for Postgres/MySQL/etc.
)
mcp.run()   # stdio MCP server — connect from Claude, a LangChain agent, or your own client
```

| Tool | What it does | Backing |
|---|---|---|
| `web_search` | DuckDuckGo search | `agentx.tools.builtin` |
| `fetch_url` | Safe HTTP(S) GET + HTML strip | `agentx.tools.builtin` |
| `text_to_speech` | Synthesize speech, returns an audio file path | `agentx.voice.tts` (edge-tts/OpenAI/pyttsx3) |
| `knowledge_search` | Keyword search over local documents — no embeddings needed | `agentx.rag.loaders` |
| `run_sql` / `list_tables` | Read-only SQL (rejects non-`SELECT`/stacked statements) — SQLite by default, or any SQLAlchemy backend via `db_url` | `sqlite3` / `sqlalchemy` (`pip install 'agentx-kit[sql]'`) |
| `calculate` | Arithmetic (`+ - * / // % **`, `sqrt/sin/cos/log/pow/abs`) via a whitelisted `ast` walk — no `eval` | `agentx.tools.builtin` |
| `get_weather` | Current conditions for a place name — free, keyless | `agentx.tools.builtin` (Open-Meteo) |
| `run_python` | Executes code in an isolated subprocess (stripped env, scratch cwd, timeout) — **process isolation, not a security sandbox**; enable only for trusted users | `agentx.tools.python_repl` |
| `jira_search_issues` / `jira_get` / `jira_create` | Search/fetch/create Jira Cloud issues | `agentx.tools.connectors` (needs `JIRA_BASE_URL`/`JIRA_EMAIL`/`JIRA_API_TOKEN`) |
| `sap_query` | Generic read-only OData query (S/4HANA, Gateway, Business One Service Layer, …) | `agentx.tools.connectors` (needs `SAP_ODATA_BASE_URL` + credentials) |
| `crm_search` / `crm_create_contact_tool` | Search/create HubSpot CRM contacts | `agentx.tools.connectors` (needs `HUBSPOT_ACCESS_TOKEN`) |

Try it:

```bash
python examples/mcp_toolkit_server.py
python examples/mcp_toolkit_client.py
```

## Or generate a project with these baked in

Pick "Integrate MCP tools?" in the wizard (or `agentx new --yes --mcp --mcp-tools
web_search,database`) and the project gets its own `src/<pkg>/mcp/server.py` + a
`mcp/client_demo.py` sample script, already registered in `mcp_servers.json` so the agent(s) can
call these tools too:

```bash
uv run my-bot-mcp-server                        # run your generated MCP server
uv run python -m my_bot.mcp.client_demo          # sample client
```
