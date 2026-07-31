"""GraphRAG: Neo4j knowledge-graph + vector hybrid retrieval, agent, and observability.

Combines semantic similarity search (what is this chunk about?) with graph traversal
(what entities connect through multiple hops?) — see ``research`` notes in the phase plan for
the GraphRAG/CypherRAG background. Install with ``agentx-kit[graphrag]`` (Neo4j driver) and
optionally ``agentx-kit[opik]`` (observability).
"""
from __future__ import annotations

from .config import GraphRAGConfig, Neo4jSettings, get_neo4j_settings, reset_neo4j_settings
from .entities import ExtractedEntity, ExtractedRelationship, ExtractionResult, extract_entities
from .ingest import IngestResult, ingest_directory, ingest_files, ingest_texts
from .schema import (
    ENTITY_LABEL,
    ENTITY_TYPES,
    CHUNK_LABEL,
    RELATIONSHIP_TYPES,
    apply_schema,
    load_schema_cypher,
)
from .store import Neo4jGraphStore

__all__ = [
    "GraphRAGConfig",
    "Neo4jSettings",
    "get_neo4j_settings",
    "reset_neo4j_settings",
    "Neo4jGraphStore",
    "CHUNK_LABEL",
    "ENTITY_LABEL",
    "ENTITY_TYPES",
    "RELATIONSHIP_TYPES",
    "apply_schema",
    "load_schema_cypher",
    "ExtractedEntity",
    "ExtractedRelationship",
    "ExtractionResult",
    "extract_entities",
    "IngestResult",
    "ingest_texts",
    "ingest_files",
    "ingest_directory",
]
