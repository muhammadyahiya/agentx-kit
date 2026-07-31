"""Tests for the GraphRAG schema module (DDL loading/splitting/application)."""
from __future__ import annotations

from unittest import mock

import pytest

from agentx.graphrag.schema import (
    ENTITY_TYPES,
    RELATIONSHIP_TYPES,
    apply_schema,
    load_schema_cypher,
    split_statements,
)
from agentx.graphrag.store import Neo4jGraphStore


class TestLoadSchemaCypher:
    def test_substitutes_vector_dimensions(self) -> None:
        text = load_schema_cypher(vector_dimensions=1536)
        assert "1536" in text
        assert "{vector_dimensions}" not in text

    def test_default_dimensions(self) -> None:
        text = load_schema_cypher()
        assert "384" in text

    def test_rejects_non_positive_dimensions(self) -> None:
        with pytest.raises(ValueError, match="vector_dimensions must be > 0"):
            load_schema_cypher(vector_dimensions=0)
        with pytest.raises(ValueError, match="vector_dimensions must be > 0"):
            load_schema_cypher(vector_dimensions=-10)


class TestSplitStatements:
    def test_splits_on_semicolons(self) -> None:
        text = "CREATE INDEX a FOR (n:A) ON (n.x);\nCREATE INDEX b FOR (n:B) ON (n.y);"
        stmts = split_statements(text)
        assert len(stmts) == 2
        assert stmts[0].startswith("CREATE INDEX a")
        assert stmts[1].startswith("CREATE INDEX b")

    def test_strips_comment_lines_and_blanks(self) -> None:
        text = "// a comment\n\nCREATE INDEX a FOR (n:A) ON (n.x);\n// trailing comment\n"
        stmts = split_statements(text)
        assert stmts == ["CREATE INDEX a FOR (n:A) ON (n.x)"]

    def test_real_schema_file_parses_into_five_statements(self) -> None:
        # chunk_id_unique, chunk_source_document, chunk_embedding (vector),
        # entity_id_unique, entity_name
        stmts = split_statements(load_schema_cypher())
        assert len(stmts) == 5
        assert any("chunk_id_unique" in s for s in stmts)
        assert any("VECTOR INDEX" in s for s in stmts)
        assert any("entity_id_unique" in s for s in stmts)


class TestApplySchema:
    def test_executes_every_statement_via_the_store(self) -> None:
        store = mock.create_autospec(Neo4jGraphStore, instance=True)

        executed = apply_schema(store, vector_dimensions=768)

        assert len(executed) == 5
        store.run_many.assert_called_once_with(executed)
        assert any("768" in s for s in executed)


class TestConstants:
    def test_relationship_types_cover_the_spec(self) -> None:
        assert set(RELATIONSHIP_TYPES) == {
            "MENTIONS", "RELATED_TO", "DEFINED_BY", "DEPENDS_ON", "LINKS_TO",
        }

    def test_entity_types_is_a_starting_set_not_exhaustive(self) -> None:
        assert "Person" in ENTITY_TYPES
        assert "Organisation" in ENTITY_TYPES
        assert "Concept" in ENTITY_TYPES
