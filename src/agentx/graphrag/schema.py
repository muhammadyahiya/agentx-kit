"""GraphRAG graph schema: node/relationship constants + DDL application.

The authoritative DDL lives in the co-located ``graph_schema.cypher`` file (see that file's
header comment for the node/relationship shapes); this module is the Python-side view of the
same schema plus the code that applies it to a live database via ``Neo4jGraphStore``.
"""
from __future__ import annotations

import re
from pathlib import Path

from .store import Neo4jGraphStore

# ── Node labels ──────────────────────────────────────────────────────────────────────────
CHUNK_LABEL = "Chunk"
ENTITY_LABEL = "Entity"
# A starting set of specific second labels an extractor may attach alongside :Entity. Not
# exhaustive — entities.py accepts any LLM-provided type string; these are just the canonical
# ones documented in the schema comment ("Entity, Concept, Person, Organisation, etc.").
ENTITY_TYPES = ("Concept", "Person", "Organisation")

# ── Relationship types ───────────────────────────────────────────────────────────────────
MENTIONS = "MENTIONS"        # (:Chunk)-[:MENTIONS]->(:Entity)
RELATED_TO = "RELATED_TO"    # (:Entity)-[:RELATED_TO]->(:Entity)
DEFINED_BY = "DEFINED_BY"    # (:Entity)-[:DEFINED_BY]->(:Entity)
DEPENDS_ON = "DEPENDS_ON"    # (:Entity)-[:DEPENDS_ON]->(:Entity)
LINKS_TO = "LINKS_TO"        # (:Entity)-[:LINKS_TO]->(:Chunk) — back-reference to source chunk

# Relationship types an NL2Cypher retriever is allowed to traverse (kept in one place so the
# schema injected into retrieval prompts and the actual graph can't silently drift apart).
RELATIONSHIP_TYPES = (MENTIONS, RELATED_TO, DEFINED_BY, DEPENDS_ON, LINKS_TO)

_SCHEMA_FILE = Path(__file__).resolve().parent / "graph_schema.cypher"
_SLUG_RE = re.compile(r"[^a-z0-9]+")


def entity_id(name: str, entity_type: str = "Concept") -> str:
    """Deterministic id an entity is MERGEd on — the key ``entity_id_unique`` enforces.

    Same (name, type) always resolves to the same id, so re-ingesting the same document (or a
    document that mentions the same entity twice) converges on one node instead of duplicating.
    """
    slug = _SLUG_RE.sub("-", name.strip().lower()).strip("-")
    return f"{entity_type.strip().lower() or 'concept'}::{slug}"


def load_schema_cypher(vector_dimensions: int = 384) -> str:
    """Return the DDL text with ``{vector_dimensions}`` substituted.

    Args:
        vector_dimensions: Must match the configured embedding provider's output dimension.
    """
    if vector_dimensions <= 0:
        raise ValueError(f"vector_dimensions must be > 0 (got {vector_dimensions})")
    text = _SCHEMA_FILE.read_text()
    return text.replace("{vector_dimensions}", str(int(vector_dimensions)))


def split_statements(cypher_text: str) -> list[str]:
    """Split a ``;``-terminated block of DDL into individual statements.

    Strips ``//`` line comments and blank statements. Assumes (true for our schema file, which
    is fully controlled) that no statement contains a literal ``;`` inside a string.
    """
    statements = []
    for raw in cypher_text.split(";"):
        lines = [
            line for line in raw.splitlines() if line.strip() and not line.strip().startswith("//")
        ]
        stmt = "\n".join(lines).strip()
        if stmt:
            statements.append(stmt)
    return statements


def describe_schema() -> str:
    """Render the graph schema as text for LLM prompt injection.

    Used both as NL2Cypher context (``graph_retrieve``'s prompt) and as the ``{graph_schema}``
    slot in the GraphRAG system prompt (``agent.py``) — one rendering, so the two can't drift.
    """
    return (
        "Nodes:\n"
        f"  (:{CHUNK_LABEL} {{chunk_id, page_number, section, heading, source_document, text, embedding}})\n"
        f"  (:{ENTITY_LABEL} {{entity_id, name, type, description}}) — may carry an additional "
        f"label from {list(ENTITY_TYPES)} or another extractor-provided type\n"
        "Relationships:\n"
        f"  (:{CHUNK_LABEL})-[:{MENTIONS}]->(:{ENTITY_LABEL})\n"
        f"  (:{ENTITY_LABEL})-[:{LINKS_TO}]->(:{CHUNK_LABEL})\n"
        f"  (:{ENTITY_LABEL})-[:{RELATED_TO}]->(:{ENTITY_LABEL})\n"
        f"  (:{ENTITY_LABEL})-[:{DEFINED_BY}]->(:{ENTITY_LABEL})\n"
        f"  (:{ENTITY_LABEL})-[:{DEPENDS_ON}]->(:{ENTITY_LABEL})\n"
    )


def apply_schema(store: Neo4jGraphStore, *, vector_dimensions: int = 384) -> list[str]:
    """Apply the GraphRAG schema (constraints + indexes) to ``store``'s database.

    Idempotent — every statement uses ``IF NOT EXISTS``, so this is safe to call on every
    application startup.

    Returns the list of statements executed (useful for logging/tests).
    """
    statements = split_statements(load_schema_cypher(vector_dimensions))
    store.run_many(statements)
    return statements
