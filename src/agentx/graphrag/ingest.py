"""Ingestion pipeline: chunk -> embed -> extract entities -> load into Neo4j.

Reuses existing agentx building blocks rather than reinventing them:
  - ``agentx.rag.pipeline.chunk_texts()`` for chunking
  - ``agentx.rag.embeddings.get_embeddings()`` for the embedding vector per chunk
  - ``agentx.graphrag.entities.extract_entities()`` for the per-chunk entity/relationship pass
  - ``agentx.graphrag.store.Neo4jGraphStore`` for every Neo4j write, batched via ``UNWIND``

Security note on dynamic labels/relationship types: entity ``type`` and relationship ``relation``
strings come from LLM output (ultimately influenced by ingested document content, i.e. not fully
trusted). Cypher labels and relationship types are always literal identifiers in the query text —
never bind parameters — in every Neo4j version, so they are whitelist-sanitized with
``_safe_entity_label``/``_safe_relation_type`` *before* being interpolated into a query string.
This is a real injection surface if skipped, not defensive-programming theater.
"""
from __future__ import annotations

import logging
import re
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..rag.embeddings import embedding_config_from_name, get_embeddings
from ..rag.pipeline import chunk_texts
from .config import GraphRAGConfig
from .entities import extract_entities
from .schema import entity_id as compute_entity_id
from .store import Neo4jGraphStore

logger = logging.getLogger(__name__)

_LABEL_RE = re.compile(r"[^A-Za-z0-9_]")
# Relationship types an extractor may assign between two entities (structural types MENTIONS/
# LINKS_TO are written directly by this module, never chosen by the LLM).
_ENTITY_RELATION_WHITELIST = frozenset({"RELATED_TO", "DEFINED_BY", "DEPENDS_ON"})

_MERGE_CHUNKS_CYPHER = """
UNWIND $rows AS row
MERGE (c:Chunk {chunk_id: row.chunk_id})
SET c.page_number = row.page_number,
    c.section = row.section,
    c.heading = row.heading,
    c.source_document = row.source_document,
    c.text = row.text,
    c.embedding = row.embedding
"""

_MENTIONS_LINKS_CYPHER = """
UNWIND $rows AS row
MATCH (c:Chunk {chunk_id: row.chunk_id})
MATCH (e:Entity {entity_id: row.entity_id})
MERGE (c)-[:MENTIONS]->(e)
MERGE (e)-[:LINKS_TO]->(c)
"""


@dataclass
class IngestResult:
    chunks_ingested: int
    entities_ingested: int
    relationships_ingested: int


def _safe_entity_label(entity_type: str) -> str | None:
    """Sanitize an LLM-provided type into a safe literal Cypher label, or ``None``.

    ``None`` means "no extra label" — the node still gets the generic ``:Entity`` label from the
    MERGE itself, it just doesn't get a second, more specific one.
    """
    cleaned = _LABEL_RE.sub("", entity_type or "").strip("_")
    if not cleaned or not cleaned[0].isalpha():
        return None
    return cleaned[:64]


def _safe_relation_type(relation: str) -> str:
    """Sanitize an LLM-provided relation into one of the whitelisted entity-relation types."""
    candidate = _LABEL_RE.sub("", (relation or "").upper())
    return candidate if candidate in _ENTITY_RELATION_WHITELIST else "RELATED_TO"


def _write_entities(store: Neo4jGraphStore, label: str | None, rows: list[dict]) -> None:
    if not rows:
        return
    label_clause = f"SET e:`{label}`" if label else ""
    store.run(
        f"""
        UNWIND $rows AS row
        MERGE (e:Entity {{entity_id: row.entity_id}})
        SET e.name = row.name, e.type = row.type, e.description = row.description
        {label_clause}
        """,
        {"rows": rows},
    )


def _write_entity_relations(store: Neo4jGraphStore, relation: str, rows: list[dict]) -> None:
    if not rows:
        return
    store.run(
        f"""
        UNWIND $rows AS row
        MATCH (a:Entity {{entity_id: row.source_id}})
        MATCH (b:Entity {{entity_id: row.target_id}})
        MERGE (a)-[:`{relation}`]->(b)
        """,
        {"rows": rows},
    )


def ingest_texts(
    texts: list[str],
    *,
    source_document: str,
    store: Neo4jGraphStore,
    config: GraphRAGConfig | None = None,
    embeddings: Any = None,
) -> IngestResult:
    """Chunk, embed, extract entities from, and load ``texts`` into the graph.

    Args:
        texts: Raw document sections/pages to ingest (each may be multi-paragraph).
        source_document: Label stored on every resulting ``Chunk`` (e.g. a filename).
        store: Where to write. Callers own its lifecycle (open/close).
        config: ``GraphRAGConfig``; defaults to ``GraphRAGConfig()``.
        embeddings: Pre-built LangChain ``Embeddings``; auto-detected when ``None`` (falls back
            to no embeddings — graph-only retrieval still works — if none are available).
    """
    cfg = config or GraphRAGConfig()
    chunks = chunk_texts(texts, chunk_size=cfg.chunk_size, chunk_overlap=cfg.chunk_overlap)
    if not chunks:
        logger.warning("No text content after chunking; nothing to ingest from '%s'.", source_document)
        return IngestResult(0, 0, 0)

    if embeddings is None:
        econfig = embedding_config_from_name(cfg.embedding_provider) if cfg.embedding_provider else None
        embeddings = get_embeddings(econfig)
    vectors: list[list[float] | None] = (
        list(embeddings.embed_documents(chunks)) if embeddings is not None else [None] * len(chunks)
    )

    chunk_ids = [str(uuid.uuid4()) for _ in chunks]
    chunk_rows = [
        {
            "chunk_id": cid, "page_number": None, "section": None, "heading": None,
            "source_document": source_document, "text": text, "embedding": vector,
        }
        for cid, text, vector in zip(chunk_ids, chunks, vectors)
    ]
    store.run(_MERGE_CHUNKS_CYPHER, {"rows": chunk_rows})
    logger.info("Ingested %d chunk(s) from '%s'.", len(chunk_rows), source_document)

    entity_rows_by_label: dict[str | None, list[dict]] = {}
    mentions_rows: list[dict] = []
    relation_rows_by_type: dict[str, list[dict]] = {}
    total_entities = 0
    total_relationships = 0

    for chunk_id, text in zip(chunk_ids, chunks):
        result = extract_entities(
            text,
            provider=cfg.entity_extraction_provider,
            model=cfg.entity_extraction_model,
        )
        name_to_id: dict[str, str] = {}
        for ent in result.entities:
            eid = compute_entity_id(ent.name, ent.type)
            name_to_id[ent.name] = eid
            label = _safe_entity_label(ent.type)
            entity_rows_by_label.setdefault(label, []).append(
                {"entity_id": eid, "name": ent.name, "type": ent.type, "description": ent.description}
            )
            mentions_rows.append({"chunk_id": chunk_id, "entity_id": eid})
        total_entities += len(result.entities)

        for rel in result.relationships:
            if rel.source not in name_to_id or rel.target not in name_to_id:
                logger.debug(
                    "Skipping relationship referencing an entity not extracted from this chunk: %r", rel
                )
                continue
            rtype = _safe_relation_type(rel.relation)
            relation_rows_by_type.setdefault(rtype, []).append(
                {"source_id": name_to_id[rel.source], "target_id": name_to_id[rel.target]}
            )
        total_relationships += len(result.relationships)

    for label, rows in entity_rows_by_label.items():
        _write_entities(store, label, rows)
    if mentions_rows:
        store.run(_MENTIONS_LINKS_CYPHER, {"rows": mentions_rows})
    for rtype, rows in relation_rows_by_type.items():
        _write_entity_relations(store, rtype, rows)

    logger.info(
        "'%s': %d chunk(s), %d entitie(s), %d relationship(s).",
        source_document, len(chunk_rows), total_entities, total_relationships,
    )
    return IngestResult(len(chunk_rows), total_entities, total_relationships)


def ingest_files(
    paths: list[str | Path],
    *,
    store: Neo4jGraphStore,
    config: GraphRAGConfig | None = None,
    loader_config: Any = None,
    **kwargs: Any,
) -> IngestResult:
    """Load documents from file paths and ingest each into the graph.

    Convenience wrapper around ``agentx.rag.loaders.load_document()`` + ``ingest_texts()`` —
    supports the same formats (PDF, Excel, CSV, Word, TXT, Markdown). Any loader/document that
    fails is logged and skipped rather than aborting the whole run.
    """
    from ..rag.loaders import LoaderConfig, load_document  # lazy import, mirrors rag.pipeline

    lcfg = loader_config or LoaderConfig()
    totals = IngestResult(0, 0, 0)
    for p in paths:
        try:
            texts = load_document(p, lcfg)
        except Exception as exc:  # noqa: BLE001 — one bad file shouldn't abort the whole batch
            logger.warning("Failed to load '%s': %s", p, exc)
            continue
        result = ingest_texts(texts, source_document=Path(p).name, store=store, config=config, **kwargs)
        totals = IngestResult(
            totals.chunks_ingested + result.chunks_ingested,
            totals.entities_ingested + result.entities_ingested,
            totals.relationships_ingested + result.relationships_ingested,
        )
    return totals


def ingest_directory(
    directory: str | Path,
    *,
    store: Neo4jGraphStore,
    config: GraphRAGConfig | None = None,
    glob: str = "**/*",
    loader_config: Any = None,
    **kwargs: Any,
) -> IngestResult:
    """Recursively load and ingest every supported document under ``directory``."""
    from ..rag.loaders import LoaderConfig, load_directory  # lazy import, mirrors rag.pipeline

    lcfg = loader_config or LoaderConfig()
    doc_map = load_directory(directory, config=lcfg, glob=glob)
    totals = IngestResult(0, 0, 0)
    for name, texts in doc_map.items():
        result = ingest_texts(texts, source_document=name, store=store, config=config, **kwargs)
        totals = IngestResult(
            totals.chunks_ingested + result.chunks_ingested,
            totals.entities_ingested + result.entities_ingested,
            totals.relationships_ingested + result.relationships_ingested,
        )
    logger.info(
        "Ingested %d document(s) from '%s' -> %d chunk(s), %d entitie(s), %d relationship(s).",
        len(doc_map), directory, totals.chunks_ingested, totals.entities_ingested, totals.relationships_ingested,
    )
    return totals
