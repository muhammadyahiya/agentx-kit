"""Tests for Neo4jGraphStore (mocked driver — no live Neo4j)."""
from __future__ import annotations

from unittest import mock

import pytest

from agentx.graphrag.config import reset_neo4j_settings
from agentx.graphrag.store import Neo4jGraphStore
from agentx.providers.base import ProviderError


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for var in ("NEO4J_URI", "NEO4J_USERNAME", "NEO4J_PASSWORD", "NEO4J_DATABASE"):
        monkeypatch.delenv(var, raising=False)
    reset_neo4j_settings()
    yield
    reset_neo4j_settings()


class _FakeRecord(dict):
    """A dict subclass stands in fine for a neo4j.Record under dict(record)."""


def _mock_driver(records: list[dict] | None = None):
    """Build a MagicMock standing in for a ``neo4j.Driver``."""
    driver = mock.MagicMock()
    session_cm = driver.session.return_value
    session = session_cm.__enter__.return_value
    # `dict(record)` in Neo4jGraphStore.run() needs each mock record to behave like a mapping.
    session.run.return_value = [_FakeRecord(r) for r in (records or [])]
    return driver, session


class TestNeo4jGraphStoreWithInjectedDriver:
    def test_run_returns_records_as_dicts(self) -> None:
        driver, session = _mock_driver([{"n.name": "Ion Thruster"}])
        store = Neo4jGraphStore(driver=driver, database="neo4j")

        rows = store.run("MATCH (n) RETURN n.name", {"x": 1})

        assert rows == [{"n.name": "Ion Thruster"}]
        driver.session.assert_called_once_with(database="neo4j")
        session.run.assert_called_once_with("MATCH (n) RETURN n.name", {"x": 1})

    def test_run_defaults_params_to_empty_dict(self) -> None:
        driver, session = _mock_driver([])
        store = Neo4jGraphStore(driver=driver, database="neo4j")

        store.run("MATCH (n) RETURN n")

        session.run.assert_called_once_with("MATCH (n) RETURN n", {})

    def test_run_many_executes_each_statement_in_sequence(self) -> None:
        driver, session = _mock_driver([])
        store = Neo4jGraphStore(driver=driver, database="neo4j")

        store.run_many(["CREATE INDEX a", "CREATE INDEX b", "CREATE INDEX c"])

        assert session.run.call_count == 3
        called_with = [c.args[0] for c in session.run.call_args_list]
        assert called_with == ["CREATE INDEX a", "CREATE INDEX b", "CREATE INDEX c"]

    def test_close_delegates_to_driver(self) -> None:
        driver, _ = _mock_driver([])
        store = Neo4jGraphStore(driver=driver, database="neo4j")

        store.close()

        driver.close.assert_called_once()

    def test_context_manager_closes_on_exit(self) -> None:
        driver, _ = _mock_driver([])

        with Neo4jGraphStore(driver=driver, database="neo4j") as store:
            assert isinstance(store, Neo4jGraphStore)

        driver.close.assert_called_once()

    def test_database_defaults_from_settings_when_not_given(self) -> None:
        driver, session = _mock_driver([])
        store = Neo4jGraphStore(driver=driver)  # no explicit database=

        store.run("MATCH (n) RETURN n")

        driver.session.assert_called_once_with(database="neo4j")  # Neo4jSettings default


class TestNeo4jGraphStoreWithoutInjectedDriver:
    def test_missing_neo4j_package_raises_actionable_error(self) -> None:
        # `neo4j` is not installed in this environment (it's an optional extra), so building a
        # store without an injected driver must raise a clear, actionable ProviderError rather
        # than a bare ImportError/ModuleNotFoundError.
        with pytest.raises(ProviderError, match=r"agentx-kit\[graphrag\]"):
            Neo4jGraphStore()
