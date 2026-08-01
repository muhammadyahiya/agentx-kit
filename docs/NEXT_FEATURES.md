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
- ✅ **`agentx doctor`** — environment diagnostics (Python/`uv`/provider
  keys/venv/Ollama/MCP `npx`/persistence), each a pure injectable-input check;
  `--json` for CI. See `agentx.scaffold.doctor`.
- ✅ **HITL approval gates** — `agentx new --hitl [--hitl-tools a,b]`. Builds a
  `libs/approvals.py` gated `ToolNode` replacement using LangGraph
  `interrupt()`/`Command(resume=...)`; `graph.py` gains
  `pending_approval`/`resume_text` (+ async variants), the REPL prompts
  `approve? [y/N]`, and `--serve` adds `GET .../pending-approval` +
  `POST .../approve`. **Scoped to a single, non-deep LangGraph agent** — multi-
  agent workers and deep-agent mode run their tool loop inside their own
  `create_react_agent` sub-graph, which needs separate support to gate
  correctly, so `ProjectSpec` rejects `--hitl` with either up front rather than
  generating a flag that silently gates nothing. Verified with a real
  interrupt→approve and interrupt→deny round-trip against the *generated*
  graph and FastAPI server (model/tools stubbed, no network).

## Gap analysis (vs. the field, 2026)

From `RESEARCH.md`'s "Top 14 enterprise features", the remaining `➖` items and
the highest-signal roadmap entries:

| Gap | Who has it | Our status |
| --- | --- | --- |
| **Template registry** (`new --from`) | create-llama use-cases, agno | none |
| **RBAC / JWT + multi-tenant** | agno | roadmap (high effort) |
| **Incremental codegen** (`generate agent`) | AgentStack | roadmap |
| **HITL for multi-agent / deep mode** | LangGraph (native) | rejected up front by `ProjectSpec._validate_hitl` — needs gating inside `create_react_agent`'s own sub-graph, separate work |

`doctor` and HITL (both shipped this cycle) were the two highest-signal picks:
`doctor` because most first-run failures are environment problems, and HITL
because it was the top remaining agent-capability gap and durable persistence
(shipped just before it) is exactly the prerequisite it needed — a LangGraph
`interrupt` needs a checkpointer to persist the paused state before a human
resumes it.

## Plan: what's next

### 1. Template registry — `agentx new --from <template>`  *(distribution win)*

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

### 2. HITL for multi-agent workers and deep mode  *(closes the scope gap)*

**Why:** today's HITL is deliberately scoped to a single, non-deep agent
because multi-agent workers and deep mode both run their tool loop inside
`create_react_agent`'s own internal sub-graph — the top-level graph the gate
wraps never sees those calls. Extending coverage needs one of: (a) building the
worker's ReAct loop manually instead of via `create_react_agent` so the tool
step is visible to the outer graph, or (b) wrapping each *tool* itself (rather
than the node) so `interrupt()` fires regardless of which sub-graph invokes it
— worth a spike to confirm interrupt/checkpoint semantics propagate correctly
through a nested, uncheckpointed `create_react_agent` call before committing
to an approach.

## Sequencing

Template registry next (distribution, low risk, no open design questions).
HITL-for-multi-agent is a larger, riskier lift (needs a runtime spike first) —
sequence it after.
