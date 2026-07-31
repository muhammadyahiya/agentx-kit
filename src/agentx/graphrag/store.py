"""Thin, mockable wrapper around the Neo4j Python driver.

Every other GraphRAG module (schema, ingest, retrieval) talks to Neo4j exclusively through
``Neo4jGraphStore.run()`` — never the driver directly — so tests can inject a
``unittest.mock.MagicMock()`` in place of a real driver/session (matching this repo's existing
test idiom for azure/* — see tests/test_azure_templates_rag.py — rather than spinning up a live
database).
"""
from __future__ import annotations

import logging
from typing import Any

from ..providers.base import require
from .config import Neo4jSettings, get_neo4j_settings

logger = logging.getLogger(__name__)


class Neo4jGraphStore:
    """Session-per-call wrapper over a ``neo4j.Driver``.

    Args:
        driver: A pre-built ``neo4j.Driver`` (e.g. injected in tests, or reused across calls).
            When ``None``, a driver is lazily built from ``settings`` (or the process-wide
            cached settings) — this requires the ``neo4j`` package (``agentx-kit[graphrag]``).
        database: Neo4j database name. Defaults to ``settings.database``.
        settings: ``Neo4jSettings`` used only when ``driver`` is ``None``. Defaults to
            ``get_neo4j_settings()``.
    """

    def __init__(
        self,
        driver: Any = None,
        *,
        database: str | None = None,
        settings: Neo4jSettings | None = None,
    ) -> None:
        settings = settings or get_neo4j_settings()
        if driver is None:
            neo4j = require("neo4j", "graphrag")
            driver = neo4j.GraphDatabase.driver(
                settings.uri, auth=(settings.username, settings.password)
            )
            logger.info("Connected to Neo4j at %s (database=%s)", settings.uri, settings.database)
        self._driver = driver
        self._database = database if database is not None else settings.database

    def run(self, cypher: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        """Execute one Cypher statement (autocommit) and return records as dicts.

        For batched writes, prefer a single call with an ``UNWIND $rows AS row`` statement and
        ``params={"rows": [...]}`` over one call per row — one network round-trip either way.
        """
        with self._driver.session(database=self._database) as session:
            result = session.run(cypher, params or {})
            return [dict(record) for record in result]

    def run_many(self, statements: list[str]) -> None:
        """Execute several independent statements in sequence (e.g. schema DDL)."""
        for stmt in statements:
            self.run(stmt)

    def close(self) -> None:
        self._driver.close()

    def __enter__(self) -> "Neo4jGraphStore":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()
