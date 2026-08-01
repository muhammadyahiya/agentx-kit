"""``ProjectSpec`` — the single source of truth for a generation run.

Both the interactive wizard and the programmatic API produce a ``ProjectSpec``;
the generator consumes it. Keeping this validated and standalone makes the whole
scaffolder testable without a TTY.
"""
from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

Framework = Literal["langgraph", "crewai"]
MemoryMode = Literal["none", "short", "long", "both"]
PromptStyle = Literal["default", "custom"]
VectorStoreBackend = Literal["chroma", "faiss", "memory"]
RagBackend = Literal["vector", "graph"]
AgentMode = Literal["chat", "autonomous", "research", "deep"]
# Where the LangGraph checkpointer persists conversation state:
#   memory    — in-process MemorySaver (dev only; state is lost on restart)
#   sqlite    — a local SqliteSaver file (survives restarts; single instance)
#   postgres  — a PostgresSaver (production: horizontal scale + crash recovery)
PersistenceBackend = Literal["memory", "sqlite", "postgres"]

# How multiple agents are wired together (LangGraph only; CrewAI always uses sequential crew).
#   supervisor  — an LLM router decides which worker acts next (dynamic, context-aware)
#   sequential  — agents run in order: agent_1 → agent_2 → … (pipeline / chain-of-thought)
#   parallel    — all agents handle the same input simultaneously; results are merged
OrchestrationMode = Literal["supervisor", "sequential", "parallel"]


def to_snake(name: str) -> str:
    s = re.sub(r"[^0-9a-zA-Z]+", "_", name.strip().lower()).strip("_")
    return s or "app"


class AgentSpec(BaseModel):
    name: str = "assistant"
    role: str = "Helpful Assistant"
    goal: str = "Help the user accomplish their task accurately."
    # Optional explicit system prompt. Blank → derived from role/goal at runtime.
    system_prompt: str = ""

    @field_validator("name")
    @classmethod
    def _slug(cls, v: str) -> str:
        return to_snake(v)


_KNOWN_EMBEDDING_PROVIDERS = frozenset({
    "", "huggingface", "hf", "openai", "azure", "cohere",
    "google", "bedrock", "aws", "voyage", "ollama",
})


class ProjectSpec(BaseModel):
    name: str = Field(..., min_length=1, description="Project name (directory + package base).")
    framework: Framework = "langgraph"
    provider: str = "openai"
    model: str = ""                       # blank → provider default
    agents: list[AgentSpec] = Field(default_factory=lambda: [AgentSpec()])
    # How agents are connected (only meaningful when len(agents) > 1 and framework == langgraph).
    orchestration: OrchestrationMode = "supervisor"
    use_rag: bool = False
    rag_backend: RagBackend = "vector"   # "vector" (chroma/faiss/memory) | "graph" (Neo4j GraphRAG)
    vector_store: VectorStoreBackend = "chroma"
    embedding_provider: str = ""     # blank → auto-detect (HF local → OpenAI → Ollama)
    agent_mode: AgentMode = "chat"   # chat | autonomous | research | deep
    # Durable state: which LangGraph checkpointer the generated graph compiles with.
    # CrewAI has no checkpointer concept, so this only affects LangGraph projects.
    persistence: PersistenceBackend = "memory"
    # Human-in-the-loop: pause before executing a gated tool call and wait for an
    # explicit approve/deny (LangGraph `interrupt`). Scoped to the single-agent,
    # non-deep graph today (see `_validate_hitl`) — the ReAct sub-agent used by
    # multi-agent workers and deep-agent mode runs its tool loop as an internal
    # black-box sub-graph, so gating individual tool calls there needs separate,
    # dedicated support rather than this same wiring.
    hitl: bool = False
    # Tool names requiring approval; empty (the default) gates every tool call.
    hitl_tools: list[str] = Field(default_factory=list)
    # ----- deep agent mode (agent_mode == "deep") -----
    deep_planning: bool = True      # give the agent a write_todos planning tool
    deep_filesystem: bool = True    # give the agent sandboxed read/write/edit/list file tools
    deep_reflection: bool = False   # add a critic/reflection revision loop after the draft answer
    # Domain seeding: "" = auto-infer from name/problem_statement; "none" = force
    # generic; else an explicit domain key (legal, medical, finance, …).
    domain: str = ""
    seed_domain_kb: bool = True
    problem_statement: str = ""      # optional free text used for domain inference
    memory: MemoryMode = "none"
    use_mcp: bool = False
    # Built-in MCP server tools to bundle when use_mcp is set (subset of
    # agentx.tools.mcp_server.AVAILABLE_MCP_TOOLS); empty + use_mcp=True → all of them.
    mcp_tools: list[str] = Field(default_factory=list)
    use_skills: bool = False
    # ----- voice / swarm / channels / UI -----
    use_voice: bool = False        # speech-to-text + text-to-speech I/O helpers
    use_subagents: bool = False    # attach sub-agents (agent-as-tool) to each agent
    streamlit: bool = False        # generate a Streamlit UI (chat + optional voice)
    claw: bool = False             # multi-channel content assistant (webhook + intent router)
    prompt_style: PromptStyle = "default"
    # ----- enterprise features -----
    observability: bool = False   # OpenTelemetry / Langfuse tracing wiring
    guardrails: bool = False      # input/output guardrails module
    serve: bool = False           # FastAPI server (REST + SSE streaming)
    docker: bool = False          # Dockerfile + docker-compose.yml
    ci: bool = False              # GitHub Actions (lint + test [+ eval])
    evals: bool = False           # LLM-as-judge eval harness (+ CI gate)
    use_cache: bool = False       # global LLM response cache (cost/latency saver)
    create_venv: bool = True
    run_sync: bool = False
    # When set, generated pyproject depends on agentx from this local path
    # (editable) instead of PyPI — used for local dev/testing.
    agentx_local_path: str | None = None

    def enable_enterprise(self) -> "ProjectSpec":
        """Turn on the full enterprise feature set in one call."""
        self.observability = self.guardrails = self.serve = True
        self.docker = self.ci = self.evals = self.use_cache = True
        return self

    @property
    def package(self) -> str:
        return to_snake(self.name)

    @property
    def slug(self) -> str:
        return re.sub(r"[^0-9a-zA-Z]+", "-", self.name.strip().lower()).strip("-") or "app"

    @property
    def durable(self) -> bool:
        """True when the graph persists state to disk/DB (not in-process MemorySaver)."""
        return self.persistence != "memory"

    @property
    def needs_memory(self) -> bool:
        return self.memory != "none"

    @property
    def use_short_memory(self) -> bool:
        return self.memory in ("short", "both")

    @property
    def use_long_memory(self) -> bool:
        return self.memory in ("long", "both")

    @property
    def multi_agent(self) -> bool:
        return len(self.agents) > 1

    @property
    def effective_mcp_tools(self) -> list[str]:
        """``mcp_tools`` if set, else every built-in MCP tool (when ``use_mcp``)."""
        from ..tools.mcp_server import AVAILABLE_MCP_TOOLS

        if not self.use_mcp:
            return []
        return list(self.mcp_tools) if self.mcp_tools else list(AVAILABLE_MCP_TOOLS)

    @field_validator("mcp_tools")
    @classmethod
    def _validate_mcp_tools(cls, v: list[str]) -> list[str]:
        from ..tools.mcp_server import AVAILABLE_MCP_TOOLS

        unknown = set(v) - set(AVAILABLE_MCP_TOOLS)
        if unknown:
            raise ValueError(f"mcp_tools must be a subset of {AVAILABLE_MCP_TOOLS} (got unknown: {sorted(unknown)})")
        return v

    @field_validator("embedding_provider")
    @classmethod
    def _validate_embedding_provider(cls, v: str) -> str:
        v = (v or "").strip().lower()
        if v not in _KNOWN_EMBEDDING_PROVIDERS:
            raise ValueError(
                f"embedding_provider must be one of {sorted(_KNOWN_EMBEDDING_PROVIDERS - {''})} "
                f"or '' for auto-detect (got {v!r})"
            )
        return v

    @field_validator("name")
    @classmethod
    def _validate_name(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("name must not be empty or whitespace-only")
        return v

    @model_validator(mode="after")
    def _validate_agents(self) -> "ProjectSpec":
        """Reject empty and name-colliding agent lists.

        Agent names become file/module names (``nodes/<name>.py``) and node-
        registry keys via :func:`to_snake`, so two agents whose names slugify to
        the same value (``"Research Bot"`` and ``"research-bot"`` → ``research_bot``)
        would silently collapse to one node while the manifest/graph still count
        both — a silently-wrong project. Fail fast instead, and require at least
        one agent (generation dereferences ``agents[0]``).
        """
        if not self.agents:
            raise ValueError("a project needs at least one agent")
        slugs = [a.name for a in self.agents]  # already snake-cased by AgentSpec
        dupes = sorted({s for s in slugs if slugs.count(s) > 1})
        if dupes:
            raise ValueError(
                f"agent names must be unique after normalization; these collide: {dupes}. "
                "Rename the agents (e.g. 'Research Bot' and 'research-bot' both become "
                "'research_bot')."
            )
        return self

    @model_validator(mode="after")
    def _validate_hitl(self) -> "ProjectSpec":
        """Restrict ``hitl`` to where it can be wired correctly today.

        The gate wraps the top-level ``ToolNode`` in the single-agent, non-deep
        graph (see ``libs/approvals.py.j2``). Multi-agent workers and deep-agent
        mode run their tool-calling loop inside a nested ``create_react_agent``
        sub-graph that this repo's graph never sees a tool call from directly —
        gating there needs dedicated support, not this same wiring, so reject it
        up front rather than silently generating a `--hitl` flag that gates
        nothing.
        """
        if not self.hitl:
            return self
        if self.framework != "langgraph":
            raise ValueError("--hitl needs framework='langgraph' (CrewAI has no interrupt/checkpointer concept)")
        if self.multi_agent:
            raise ValueError(
                "--hitl only supports a single agent today — each multi-agent worker runs its "
                "tool loop inside its own ReAct sub-graph, which this graph can't gate per call."
            )
        if self.agent_mode == "deep":
            raise ValueError(
                "--hitl doesn't support agent_mode='deep' yet — the deep agent runs its tool "
                "loop inside its own ReAct sub-graph, same limitation as multi-agent workers."
            )
        return self
