"""Retrieval: intent classification + vector/graph/hybrid context fetching.

``retrieve()`` implements the router from the design notes::

    classify_intent(query) -> "vector" | "graph" | "hybrid"
      |
      +-- "vector" -> Neo4j vector search  -> [VECTOR] context
      +-- "graph"  -> NL2Cypher traversal  -> [GRAPH] context
      +-- "hybrid" -> both, deduplicated

The vector leg queries Neo4j's own native vector index (``chunk_embedding``, created in Phase 1)
directly, rather than a separate FAISS/Chroma store — the ``:Chunk`` nodes it created already
carry the ``page_number``/``section``/``heading``/``source_document`` metadata the system prompt's
[VECTOR] context format documents, and duplicating that into a second store would just invite the
two to drift.

Safety: NL2Cypher output is LLM-generated text that ends up executing against a live database.
The database's own syntax validation ("CypherRAG... the database engine acts as a validator")
only rejects malformed Cypher — not syntactically valid but destructive Cypher. This is the one
place in GraphRAG where LLM output becomes an executable query, so ``_is_read_only_cypher`` denies
CREATE/MERGE/DELETE/SET/REMOVE/DROP/LOAD CSV *before* anything reaches ``store.run()``.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel

from ..providers import get_chat_model
from ..structured import structured_model
from .config import GraphRAGConfig
from .observability import opik_track
from .schema import describe_schema
from .store import Neo4jGraphStore

logger = logging.getLogger(__name__)

Intent = Literal["vector", "graph", "hybrid"]

_WRITE_KEYWORDS_RE = re.compile(
    r"\b(CREATE|MERGE|DELETE|DETACH|SET|REMOVE|DROP|LOAD\s+CSV)\b", re.IGNORECASE
)

_VECTOR_QUERY_CYPHER = """
CALL db.index.vector.queryNodes('chunk_embedding', $k, $query_vector)
YIELD node, score
RETURN node.chunk_id AS chunk_id, node.text AS text, node.page_number AS page_number,
       node.section AS section, node.heading AS heading,
       node.source_document AS source_document, score
ORDER BY score DESC
"""

_INTENT_PROMPT = """Classify the user's question into exactly one retrieval strategy:

- "vector": asks about a single concept or fact — semantic similarity is enough.
- "graph": asks how entities connect, relate, or depend on each other, or needs multi-hop
  reasoning ("how does X connect to Y", causality, relationships between things).
- "hybrid": needs both — a concept explanation AND how it relates to other things.

Respond with ONLY one word: vector, graph, or hybrid.

QUESTION: {query}
"""
_KEYWORD_HINTS = ("connect", "relationship", "relate", "path", "depend", "cause", "link", "between")

_CYPHER_GEN_PROMPT = """You translate natural-language questions into a single read-only Cypher
query against a Neo4j knowledge graph.

GRAPH SCHEMA:
{schema}

Respond with ONLY the Cypher query — no prose, no markdown fences, no explanation. The query MUST
be read-only (MATCH / OPTIONAL MATCH / WHERE / WITH / RETURN / ORDER BY / LIMIT only) — never
CREATE, MERGE, DELETE, SET, REMOVE, DROP, or LOAD CSV.

QUESTION: {query}
"""


class _IntentClassification(BaseModel):
    intent: Intent


@dataclass
class VectorHit:
    chunk_id: str
    text: str
    score: float
    page_number: int | None = None
    section: str | None = None
    heading: str | None = None
    source_document: str | None = None


@dataclass
class GraphPath:
    cypher: str
    records: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class RetrievalContext:
    intent: Intent
    vector_hits: list[VectorHit] = field(default_factory=list)
    graph_path: GraphPath | None = None


def classify_intent(query: str, *, provider: str | None = None, model: str | None = None) -> Intent:
    """Classify ``query`` into "vector" | "graph" | "hybrid".

    Tries an LLM classification first; on any failure (no provider configured, bad/unparseable
    output) falls back to a keyword heuristic so the router always has a route to take.
    """
    try:
        llm = structured_model(_IntentClassification, provider, model)
        result = llm.invoke(_INTENT_PROMPT.format(query=query))
        classification = (
            result if isinstance(result, _IntentClassification)
            else _IntentClassification.model_validate(result)
        )
        return classification.intent
    except Exception as exc:  # noqa: BLE001 — degrade to the keyword heuristic, never raise
        logger.debug("Intent classification failed (%s); falling back to keyword heuristic.", exc)
    return _keyword_intent(query)


def _keyword_intent(query: str) -> Intent:
    hits = sum(1 for kw in _KEYWORD_HINTS if kw in query.lower())
    if hits >= 2:
        return "hybrid"
    if hits >= 1:
        return "graph"
    return "vector"


@opik_track(name="vector_retrieve")
def vector_retrieve(
    query: str, *, store: Neo4jGraphStore, embeddings: Any, top_k: int = 5,
) -> list[VectorHit]:
    """Semantically similar chunks via Neo4j's native vector index (built in Phase 1).

    Args:
        embeddings: A LangChain ``Embeddings`` instance — must match the provider/dimension the
            chunks were embedded with at ingest time (``GraphRAGConfig.vector_dimensions``).
    """
    if not query or not query.strip():
        return []
    query_vector = embeddings.embed_query(query)
    rows = store.run(_VECTOR_QUERY_CYPHER, {"k": top_k, "query_vector": query_vector})
    return [VectorHit(**row) for row in rows]


def _strip_fence(text: Any) -> str:
    if not isinstance(text, str):
        return ""
    s = text.strip()
    if s.startswith("```"):
        s = s[3:]
        if s[:6].lower() == "cypher":
            s = s[6:]
        elif s[:4].lower() == "json":
            s = s[4:]
        s = s.strip().rstrip("`").strip()
    return s


def _is_read_only_cypher(cypher: str) -> bool:
    return bool(cypher) and not _WRITE_KEYWORDS_RE.search(cypher)


@opik_track(name="graph_retrieve")
def graph_retrieve(
    query: str,
    *,
    store: Neo4jGraphStore,
    provider: str | None = None,
    model: str | None = None,
    schema_text: str | None = None,
) -> GraphPath:
    """NL2Cypher: an LLM writes Cypher given the schema; the database validates + executes it.

    Returns an empty ``GraphPath`` (and logs) rather than raising if generation fails, the
    generated query isn't read-only, or execution fails (malformed/hallucinated syntax — "the
    database engine acts as a validator; any malformed or hallucinated syntax is rejected during
    execution").
    """
    if not query or not query.strip():
        return GraphPath(cypher="", records=[])

    prompt = _CYPHER_GEN_PROMPT.format(schema=schema_text or describe_schema(), query=query)
    try:
        response = get_chat_model(provider, model).invoke(prompt)
        cypher = _strip_fence(getattr(response, "content", response))
    except Exception as exc:  # noqa: BLE001 — degrade to an empty path, never raise
        logger.warning("Cypher generation failed: %s", exc)
        return GraphPath(cypher="", records=[])

    if not _is_read_only_cypher(cypher):
        logger.warning("Refusing to execute non-read-only or empty generated Cypher: %r", cypher)
        return GraphPath(cypher=cypher, records=[])

    try:
        records = store.run(cypher)
    except Exception as exc:  # noqa: BLE001 — the DB rejected malformed/hallucinated Cypher
        logger.warning("Generated Cypher failed to execute (rejected by the database): %s", exc)
        return GraphPath(cypher=cypher, records=[])

    return GraphPath(cypher=cypher, records=records)


@opik_track(name="hybrid_retrieve")
def hybrid_retrieve(
    query: str,
    *,
    store: Neo4jGraphStore,
    embeddings: Any,
    top_k: int = 5,
    provider: str | None = None,
    model: str | None = None,
    schema_text: str | None = None,
) -> RetrievalContext:
    """Run the vector and graph legs and merge/deduplicate.

    Dedup is best-effort: a vector hit is dropped only when the NL2Cypher result happens to
    return a field literally named ``chunk_id`` for the same chunk (the LLM chooses what a
    generated query's RETURN clause looks like, so this cannot be guaranteed in general).
    """
    vector_hits = vector_retrieve(query, store=store, embeddings=embeddings, top_k=top_k)
    graph_path = graph_retrieve(
        query, store=store, provider=provider, model=model, schema_text=schema_text
    )
    graph_chunk_ids = {r.get("chunk_id") for r in graph_path.records if isinstance(r, dict)}
    deduped = [h for h in vector_hits if h.chunk_id not in graph_chunk_ids]
    return RetrievalContext(intent="hybrid", vector_hits=deduped, graph_path=graph_path)


def retrieve(
    query: str,
    *,
    store: Neo4jGraphStore,
    embeddings: Any = None,
    config: GraphRAGConfig | None = None,
    provider: str | None = None,
    model: str | None = None,
) -> RetrievalContext:
    """The Phase 3 router: ``classify_intent(query)`` then fetch the matching context leg(s)."""
    cfg = config or GraphRAGConfig()
    intent = classify_intent(query, provider=provider, model=model)

    if intent == "vector":
        hits = vector_retrieve(query, store=store, embeddings=embeddings, top_k=cfg.top_k)
        return RetrievalContext(intent="vector", vector_hits=hits, graph_path=None)
    if intent == "graph":
        path = graph_retrieve(query, store=store, provider=provider, model=model)
        return RetrievalContext(intent="graph", vector_hits=[], graph_path=path)
    return hybrid_retrieve(
        query, store=store, embeddings=embeddings, top_k=cfg.top_k, provider=provider, model=model,
    )
