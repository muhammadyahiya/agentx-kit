"""The GraphRAG agent: a 2-node LangGraph pipeline wired with the refined system prompt.

The retrieval router's classify -> vector|graph|hybrid branching (the design notes' "Retrieval
router logic (LangGraph node)") already lives in ``retrieval.retrieve()`` — well-tested as a plain
function in Phase 3, and deliberately *not* re-decomposed into several top-level StateGraph nodes
with conditional edges here. Doing that would duplicate routing logic that already works and, per
this repo's ``agents/research.py`` precedent, add exactly the kind of tool-calling-shaped fragility
that breaks on small/local models for no benefit — the routing decision doesn't need LangGraph's
machinery, only the overall agent turn does. So this module's graph is simply::

    START -> retrieve -> generate -> END

where the "retrieve" node calls ``retrieval.retrieve()`` and the "generate" node fills the system
prompt's ``{graph_schema}``/``{vector_context}``/``{graph_context}`` slots and calls the LLM.

Memory: optional ``agentx.memory.store.ConversationMemory`` (this repo's existing, dependency-free
short-term memory — not a separate LangGraph checkpointer concept) is threaded through prior
turns when provided.

``langgraph`` is an optional extra (``agentx-kit[langgraph]``) and is lazy-imported inside
``_build_graph`` so importing this module doesn't force it on callers who only need ingestion or
retrieval.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, TypedDict

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from ..memory.store import ConversationMemory
from ..observability import get_callbacks
from ..providers import get_chat_model
from .config import GraphRAGConfig
from .observability import score_answer
from .retrieval import GraphPath, Intent, RetrievalContext, VectorHit, retrieve
from .schema import describe_schema
from .store import Neo4jGraphStore

logger = logging.getLogger(__name__)

# The refined system prompt, injected verbatim — see the design notes for the rationale behind
# each section (retrieval-strategy weighting, citation format, no-hallucinated-relationships rule).
GRAPHRAG_SYSTEM_PROMPT = """You are a knowledge-graph-augmented research assistant.

CONTEXT SOURCES you receive per query:
1. [VECTOR] — semantically similar document chunks (page, section, heading, source_document).
2. [GRAPH] — entity relationships retrieved via Cypher traversal (nodes, relationships, paths).

RETRIEVAL STRATEGY:
- If the question asks about a single concept → weight VECTOR results (70 %) and GRAPH context (30 %).
- If the question asks about relationships, causality, or connections between entities → weight GRAPH (70 %) and VECTOR (30 %).
- If the question asks "how does X connect to Y" or involves multi-hop reasoning → use GRAPH paths ONLY and cite the relationship chain.

ANSWER FORMAT:
- Lead with the direct answer.
- Cite the source document, page number, and section for every factual claim.
- For graph-traversal results, show the entity chain: Entity A --[RELATION]--> Entity B.
- Never hallucinate a relationship that does not appear in the GRAPH context.
- If neither context source contains the answer, say so explicitly.

GRAPH SCHEMA (injected at runtime from Neo4j):
{graph_schema}

VECTOR CHUNKS:
{vector_context}

GRAPH PATHS:
{graph_context}
"""


class _AgentState(TypedDict):
    query: str
    context: RetrievalContext | None
    answer: str
    rendered_context: str


@dataclass
class GraphRAGAnswer:
    query: str
    answer: str
    intent: Intent
    vector_hits: list[VectorHit]
    graph_path: GraphPath | None
    scores: dict[str, float | None]


def _render_vector_context(hits: list[VectorHit]) -> str:
    if not hits:
        return "(no vector results)"
    lines = []
    for h in hits:
        loc = ", ".join(
            filter(None, [h.source_document, f"p.{h.page_number}" if h.page_number else None, h.section, h.heading])
        )
        lines.append(f"[{loc or h.chunk_id}] {h.text}")
    return "\n\n".join(lines)


def _render_graph_context(path: GraphPath | None) -> str:
    if path is None or not path.records:
        return "(no graph results)"
    lines = [f"Cypher: {path.cypher}"]
    for record in path.records:
        lines.append(" | ".join(f"{k}={v}" for k, v in record.items()))
    return "\n".join(lines)


class GraphRAGAgent:
    """A retrieval-aware Q&A agent over a GraphRAG-ingested Neo4j knowledge graph."""

    def __init__(
        self,
        *,
        store: Neo4jGraphStore,
        embeddings: Any = None,
        config: GraphRAGConfig | None = None,
        provider: str | None = None,
        model: str | None = None,
        system_prompt: str = GRAPHRAG_SYSTEM_PROMPT,
        memory: ConversationMemory | None = None,
        score_responses: bool = True,
    ) -> None:
        self._store = store
        self._embeddings = embeddings
        self._config = config or GraphRAGConfig()
        self._provider = provider
        self._model = model
        self._system_prompt = system_prompt
        self._memory = memory
        self._score_responses = score_responses
        self._graph = self._build_graph()

    @classmethod
    def create(
        cls,
        *,
        store: Neo4jGraphStore | None = None,
        embeddings: Any = None,
        config: GraphRAGConfig | None = None,
        provider: str | None = None,
        model: str | None = None,
        memory: bool = False,
        **kwargs: Any,
    ) -> "GraphRAGAgent":
        """Convenience factory — builds a default ``Neo4jGraphStore`` from settings if not given."""
        return cls(
            store=store or Neo4jGraphStore(),
            embeddings=embeddings,
            config=config,
            provider=provider,
            model=model,
            memory=ConversationMemory() if memory else None,
            **kwargs,
        )

    def _build_graph(self):
        from langgraph.graph import END, START, StateGraph

        def node_retrieve(state: _AgentState) -> dict:
            context = retrieve(
                state["query"],
                store=self._store,
                embeddings=self._embeddings,
                config=self._config,
                provider=self._provider,
                model=self._model,
            )
            return {"context": context}

        def node_generate(state: _AgentState) -> dict:
            context = state["context"]
            vector_text = _render_vector_context(context.vector_hits if context else [])
            graph_text = _render_graph_context(context.graph_path if context else None)
            system = self._system_prompt.format(
                graph_schema=describe_schema(), vector_context=vector_text, graph_context=graph_text,
            )
            messages: list[Any] = [SystemMessage(content=system)]
            if self._memory is not None:
                for turn in self._memory.as_messages():
                    cls_ = HumanMessage if turn["role"] == "user" else AIMessage
                    messages.append(cls_(content=turn["content"]))
            messages.append(HumanMessage(content=state["query"]))
            response = get_chat_model(self._provider, self._model).invoke(
                messages, config={"callbacks": get_callbacks()}
            )
            return {
                "answer": str(getattr(response, "content", response) or ""),
                "rendered_context": f"{vector_text}\n\n{graph_text}",
            }

        graph = StateGraph(_AgentState)
        graph.add_node("retrieve", node_retrieve)
        graph.add_node("generate", node_generate)
        graph.add_edge(START, "retrieve")
        graph.add_edge("retrieve", "generate")
        graph.add_edge("generate", END)
        return graph.compile()

    def ask(self, query: str) -> GraphRAGAnswer:
        """Answer ``query`` — runs retrieve -> generate and returns the cited context alongside it."""
        result = self._graph.invoke({"query": query, "context": None, "answer": "", "rendered_context": ""})
        return self._to_answer(query, result)

    async def aask(self, query: str) -> GraphRAGAnswer:
        """Async counterpart of :meth:`ask`."""
        result = await self._graph.ainvoke(
            {"query": query, "context": None, "answer": "", "rendered_context": ""}
        )
        return self._to_answer(query, result)

    def _to_answer(self, query: str, result: dict) -> GraphRAGAnswer:
        context: RetrievalContext = result["context"]
        answer = result["answer"]
        if self._memory is not None:
            self._memory.add_user(query)
            self._memory.add_ai(answer)
        scores = (
            score_answer(query, answer, result.get("rendered_context", ""))
            if self._score_responses
            else dict.fromkeys(("answer_relevance", "context_precision", "hallucination"))
        )
        return GraphRAGAnswer(
            query=query,
            answer=answer,
            intent=context.intent,
            vector_hits=context.vector_hits,
            graph_path=context.graph_path,
            scores=scores,
        )
