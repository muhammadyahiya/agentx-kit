# Next features — research & plan

A grounded plan for what `agentx-kit` builds next, derived from the competitive
survey in [`RESEARCH.md`](../RESEARCH.md), the [`ROADMAP.md`](../ROADMAP.md), and
a 2026 scan of the leading agent frameworks/scaffolders (LangGraph CLI,
create-llama, agno, CrewAI CLI, AgentStack, pydantic-ai). This doc pairs each
proposed feature with a concrete implementation plan.

## Shipped in this cycle

- ✅ **Durable persistence** — `agentx new --persistence memory|sqlite|postgres`.
  Every generated LangGraph project used to hard-code `MemorySaver` (state lost
  on restart) while its `server.py` already exposed session/history endpoints
  that *assume* durability. A single `libs/checkpointer.py` factory
  (`get_checkpointer()`) now backs all four `build_graph` variants, extras
  (`checkpoint-sqlite` / `checkpoint-postgres`), config + `.env`, the manifest,
  the wizard, and `agentx validate`. Verified with a real SQLite persist
  round-trip against the generated factory.

## Gap analysis (vs. the field, 2026)

From `RESEARCH.md`'s "Top 14 enterprise features", the remaining `➖` items and
the highest-signal roadmap entries:

| Gap | Who has it | Our status |
| --- | --- | --- |
| **HITL / approval gates** (`interrupt`) | LangGraph, create-llama, agno, autogen | documented only — no generated wiring |
| **Env diagnostics** (`doctor`) | (partial: langgraph `dev` preflight) | none |
| **Template registry** (`new --from`) | create-llama use-cases, agno | none |
| **RBAC / JWT + multi-tenant** | agno | roadmap (high effort) |
| **Incremental codegen** (`generate agent`) | AgentStack | roadmap |

Durable persistence (now shipped) was the natural first pick: it's the
foundation HITL builds on — a LangGraph `interrupt` needs a checkpointer to
persist the paused state before a human resumes it.

## Plan: the next three

### 1. `agentx doctor` — environment diagnostics  *(small, high-DX, self-contained)*

**Why:** the #2 reliability/DX roadmap item. Most first-run failures are
environment problems (missing provider key, no `uv`, Ollama not running, `npx`
absent for MCP). A single diagnostic that prints *what's wrong and the fix* is
disproportionately valuable and has no external dependencies.

**Plan:**
- New `agentx doctor [--project PATH]` command → `agentx.scaffold.doctor`.
- Checks (each a pure function returning a `Finding(level, message, fix)`):
  - `uv` on PATH (+ version); Python version in the supported range.
  - For a project dir: read `agentx.json`, cross-check the provider's env vars
    are set (reuse `providers.get_spec(...).env_vars`), `.venv` exists, extras
    in `pyproject` match the manifest.
  - Provider reachability: Ollama `GET /api/tags` when provider is ollama;
    otherwise presence (not validity) of the API key.
  - MCP: `npx` present when `mcp_servers.json` references stdio `npx` servers.
  - Persistence: sqlite path writable / postgres URL parseable.
- Rich table output; exit 1 on any error-level finding (warnings exit 0), mirroring
  `agentx validate`. Fully unit-testable with monkeypatched env/`shutil.which`.

### 2. Human-in-the-loop approval gates  *(marquee capability; builds on persistence)*

**Why:** the top remaining agent-capability gap (`RESEARCH.md` #7). "Pause
before a high-risk tool call and wait for a human yes/no" is table-stakes for
production agents and every major competitor ships it.

**Plan:**
- `agentx new --hitl` (+ `--hitl-tools a,b` to gate specific tools; default: all
  write/side-effecting tools).
- Requires a durable checkpointer — if `--hitl` is set with `--persistence memory`,
  emit a warning and keep memory (interrupts still work within a live process).
- Generated wiring: wrap the LangGraph `ToolNode` so gated tool calls raise
  `interrupt({...})` with the pending call; `main.py`/`server.py` gain a
  resume path (`Command(resume=...)`) and a `POST /sessions/{id}/approve`
  endpoint.
- A `libs/approvals.py` module holds the gate predicate + interrupt payload
  shape so it's editable in one place.
- Verifiable without an LLM: generate → compile → assert the interrupt/resume
  wiring; a scripted round-trip through the compiled graph with a stub tool.

### 3. Template registry — `agentx new --from <template>`  *(distribution win)*

**Why:** create-llama's use-case wizard and agno's templates drive adoption. A
named starter (`rag-chatbot`, `voice-assistant`, `research-crew`,
`support-triage`) collapses a dozen flags into one command.

**Plan:**
- Ship a handful of curated `ProjectSpec` presets in
  `agentx.scaffold.presets` (just data — a preset is a `dict` of spec fields).
- `agentx new --from rag-chatbot -n mybot` loads the preset, then any explicit
  flags override it; `--list-templates` prints the catalog.
- Zero new template files — presets reuse the existing generator, so this is
  low-risk and immediately testable (generate each preset → compile).

## Sequencing

`doctor` first (small, unblocks user support), then HITL (marquee, now that
persistence exists), then the template registry (distribution). Each is an
independent PR.
