"""GraphRAG configuration: Neo4j connection settings + pipeline knobs.

``Neo4jSettings`` mirrors ``agentx.azure.config.AzureSettings`` (pydantic-settings,
env-var aliases, module-level cache + reset for test isolation). ``GraphRAGConfig`` mirrors
``agentx.rag.pipeline.RAGConfig`` (a validated Pydantic model for the ingestion/retrieval knobs).

Neo4j AuraDB vs. self-hosted: ``uri`` accepts either a ``neo4j+s://...databases.neo4j.io`` AuraDB
connection string or a local ``bolt://localhost:7687`` (e.g. the official ``neo4j`` Docker image) —
the driver protocol is identical either way, so local Docker is a drop-in stand-in for AuraDB
during development.
"""
from __future__ import annotations

from functools import lru_cache

from pydantic import BaseModel, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Neo4jSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    uri: str = Field(
        default="bolt://localhost:7687", alias="NEO4J_URI",
        description="bolt://... (local/Docker) or neo4j+s://...databases.neo4j.io (AuraDB).",
    )
    username: str = Field(default="neo4j", alias="NEO4J_USERNAME")
    password: str = Field(default="neo4j", alias="NEO4J_PASSWORD")
    database: str = Field(default="neo4j", alias="NEO4J_DATABASE")


@lru_cache
def get_neo4j_settings() -> Neo4jSettings:
    return Neo4jSettings()


def reset_neo4j_settings() -> None:
    """Clear the ``get_neo4j_settings()`` cache — re-reads env/.env on next call.

    Tests that mutate Neo4j env vars between cases should call this.
    """
    get_neo4j_settings.cache_clear()


class GraphRAGConfig(BaseModel):
    """Configuration for the GraphRAG ingestion + retrieval pipeline.

    Invariants (enforced at construction time): chunk_size > 0, 0 <= chunk_overlap < chunk_size.
    """

    chunk_size: int = Field(default=800, gt=0, description="Character target per chunk (> 0).")
    chunk_overlap: int = Field(
        default=120, ge=0, description="Overlap between adjacent chunks (>= 0, < chunk_size).",
    )
    embedding_provider: str = Field(
        default="", description="Blank -> auto-detect (see agentx.rag.embeddings.auto_embeddings).",
    )
    vector_dimensions: int = Field(
        default=384, gt=0,
        description="Must match the embedding provider's output dimension (384 for the default "
        "HuggingFace bge-small model). Used to create the Neo4j vector index.",
    )
    # Entity extraction defaults to a small local Ollama model to keep ingestion cost near zero —
    # this is independent of whatever chat provider the rest of a project uses, since extraction
    # runs once per chunk and can be a meaningful cost multiplier at scale. Override explicitly to
    # reuse a stronger/hosted provider instead.
    entity_extraction_provider: str = Field(default="ollama")
    entity_extraction_model: str = Field(default="llama3.2")
    top_k: int = Field(default=5, gt=0, description="Default result count for vector/graph retrieval.")
    max_hops: int = Field(default=2, gt=0, description="Default traversal depth for graph retrieval.")

    model_config = {"extra": "allow"}

    @model_validator(mode="after")
    def _check_overlap_lt_chunk_size(self) -> "GraphRAGConfig":
        if self.chunk_overlap >= self.chunk_size:
            raise ValueError(
                f"chunk_overlap ({self.chunk_overlap}) must be < chunk_size ({self.chunk_size}); "
                "otherwise chunking cannot make progress."
            )
        return self
