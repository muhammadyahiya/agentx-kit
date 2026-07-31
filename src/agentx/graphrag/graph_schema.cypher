// GraphRAG knowledge-graph schema (Neo4j / Cypher).
//
// Applied once per database via agentx.graphrag.schema.apply_schema(). Every statement is
// idempotent (IF NOT EXISTS) and safe to re-run against an already-initialized database.
//
// `{vector_dimensions}` is substituted by apply_schema() before execution — the vector index
// must be created with a fixed dimension matching whatever embedding provider is configured
// (e.g. 384 for BAAI/bge-small-en-v1.5, 1536 for OpenAI text-embedding-3-small).
//
// Node shape (see agentx.graphrag.schema for the Python-side constants):
//   (:Chunk {chunk_id, page_number, section, heading, source_document, text, embedding})
//   (:Entity[:Concept|:Person|:Organisation|...] {entity_id, name, type, description})
// Relationship types: MENTIONS, RELATED_TO, DEFINED_BY, DEPENDS_ON, LINKS_TO (see schema.py).

// ---- Chunk nodes: one per ingested document chunk ----

CREATE CONSTRAINT chunk_id_unique IF NOT EXISTS
FOR (c:Chunk) REQUIRE c.chunk_id IS UNIQUE;

CREATE INDEX chunk_source_document IF NOT EXISTS
FOR (c:Chunk) ON (c.source_document);

CREATE VECTOR INDEX chunk_embedding IF NOT EXISTS
FOR (c:Chunk) ON (c.embedding)
OPTIONS {indexConfig: {`vector.dimensions`: {vector_dimensions}, `vector.similarity_function`: 'cosine'}};

// ---- Entity nodes: extracted per-chunk, every entity carries the generic :Entity label plus
//      (optionally) one more specific label chosen by the extractor (Concept/Person/Organisation/...) ----

CREATE CONSTRAINT entity_id_unique IF NOT EXISTS
FOR (e:Entity) REQUIRE e.entity_id IS UNIQUE;

CREATE INDEX entity_name IF NOT EXISTS
FOR (e:Entity) ON (e.name);
