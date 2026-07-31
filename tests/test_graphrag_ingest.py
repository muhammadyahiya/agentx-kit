"""Tests for the GraphRAG ingestion pipeline (mocked store/embeddings/extraction)."""
from __future__ import annotations

from unittest import mock

from agentx.graphrag.config import GraphRAGConfig
from agentx.graphrag.entities import ExtractedEntity, ExtractedRelationship, ExtractionResult
from agentx.graphrag.ingest import (
    IngestResult,
    _safe_entity_label,
    _safe_relation_type,
    ingest_directory,
    ingest_files,
    ingest_texts,
)
from agentx.graphrag.store import Neo4jGraphStore

_CFG = GraphRAGConfig(chunk_size=1000, chunk_overlap=0)


def _mock_store() -> Neo4jGraphStore:
    return mock.create_autospec(Neo4jGraphStore, instance=True)


def _cypher_calls(store) -> list[str]:
    """The Cypher text of every store.run() call, for substring assertions."""
    return [c.args[0] for c in store.run.call_args_list]


class TestSafeEntityLabel:
    def test_valid_label_passes_through(self) -> None:
        assert _safe_entity_label("Person") == "Person"

    def test_strips_unsafe_characters(self) -> None:
        assert _safe_entity_label("Person`}) DETACH DELETE n //") == "PersonDETACHDELETEn"

    def test_empty_or_non_alpha_start_returns_none(self) -> None:
        assert _safe_entity_label("") is None
        assert _safe_entity_label("123abc") is None
        assert _safe_entity_label("___") is None

    def test_truncates_to_64_chars(self) -> None:
        assert len(_safe_entity_label("A" * 200)) == 64


class TestSafeRelationType:
    def test_whitelisted_passes_through(self) -> None:
        assert _safe_relation_type("DEFINED_BY") == "DEFINED_BY"
        assert _safe_relation_type("DEPENDS_ON") == "DEPENDS_ON"

    def test_case_insensitive(self) -> None:
        assert _safe_relation_type("defined_by") == "DEFINED_BY"

    def test_unknown_relation_defaults_to_related_to(self) -> None:
        assert _safe_relation_type("CAUSES") == "RELATED_TO"
        assert _safe_relation_type("") == "RELATED_TO"
        assert _safe_relation_type("DROP DATABASE") == "RELATED_TO"


class TestIngestTextsEmptyInput:
    def test_empty_texts_returns_zero_result_without_touching_the_store(self) -> None:
        store = _mock_store()

        result = ingest_texts([], source_document="doc.md", store=store, config=_CFG)

        assert result == IngestResult(0, 0, 0)
        store.run.assert_not_called()

    def test_blank_texts_returns_zero_result(self) -> None:
        store = _mock_store()

        result = ingest_texts(["   ", "\n\n"], source_document="doc.md", store=store, config=_CFG)

        assert result == IngestResult(0, 0, 0)
        store.run.assert_not_called()


class TestIngestTextsHappyPath:
    def test_single_chunk_no_entities(self) -> None:
        store = _mock_store()
        with (
            mock.patch("agentx.graphrag.ingest.get_embeddings", return_value=None),
            mock.patch("agentx.graphrag.ingest.extract_entities", return_value=ExtractionResult()),
        ):
            result = ingest_texts(["Xenon is a noble gas."], source_document="doc.md", store=store, config=_CFG)

        assert result == IngestResult(1, 0, 0)
        calls = _cypher_calls(store)
        assert len(calls) == 1  # only the chunk MERGE; no entities/relations to write
        assert "MERGE (c:Chunk" in calls[0]

    def test_embedding_none_stores_null_embedding_without_crashing(self) -> None:
        store = _mock_store()
        with (
            mock.patch("agentx.graphrag.ingest.get_embeddings", return_value=None),
            mock.patch("agentx.graphrag.ingest.extract_entities", return_value=ExtractionResult()),
        ):
            ingest_texts(["Short text."], source_document="doc.md", store=store, config=_CFG)

        rows = store.run.call_args_list[0].args[1]["rows"]
        assert rows[0]["embedding"] is None

    def test_pre_built_embeddings_are_used_when_provided(self) -> None:
        store = _mock_store()
        fake_embeddings = mock.MagicMock()
        fake_embeddings.embed_documents.return_value = [[0.1, 0.2, 0.3]]
        with mock.patch("agentx.graphrag.ingest.extract_entities", return_value=ExtractionResult()):
            ingest_texts(
                ["Short text."], source_document="doc.md", store=store, config=_CFG, embeddings=fake_embeddings,
            )

        fake_embeddings.embed_documents.assert_called_once()
        rows = store.run.call_args_list[0].args[1]["rows"]
        assert rows[0]["embedding"] == [0.1, 0.2, 0.3]

    def test_entities_are_written_with_a_dynamic_label(self) -> None:
        store = _mock_store()
        extraction = ExtractionResult(
            entities=[ExtractedEntity(name="Ion Thruster", type="Concept", description="A thruster.")],
        )
        with (
            mock.patch("agentx.graphrag.ingest.get_embeddings", return_value=None),
            mock.patch("agentx.graphrag.ingest.extract_entities", return_value=extraction),
        ):
            result = ingest_texts(["Ion thrusters are neat."], source_document="doc.md", store=store, config=_CFG)

        assert result == IngestResult(1, 1, 0)
        calls = _cypher_calls(store)
        assert any("MERGE (c:Chunk" in c for c in calls)
        assert any("MERGE (e:Entity" in c and "SET e:`Concept`" in c for c in calls)
        assert any("MERGE (c)-[:MENTIONS]->(e)" in c and "MERGE (e)-[:LINKS_TO]->(c)" in c for c in calls)

    def test_relationship_between_two_entities_in_the_same_chunk(self) -> None:
        store = _mock_store()
        extraction = ExtractionResult(
            entities=[
                ExtractedEntity(name="Xenon", type="Concept"),
                ExtractedEntity(name="Ion Thruster", type="Concept"),
            ],
            relationships=[
                ExtractedRelationship(source="Xenon", relation="DEPENDS_ON", target="Ion Thruster"),
            ],
        )
        with (
            mock.patch("agentx.graphrag.ingest.get_embeddings", return_value=None),
            mock.patch("agentx.graphrag.ingest.extract_entities", return_value=extraction),
        ):
            result = ingest_texts(["Xenon fuels ion thrusters."], source_document="doc.md", store=store, config=_CFG)

        assert result == IngestResult(1, 2, 1)
        calls = _cypher_calls(store)
        assert any("MERGE (a)-[:`DEPENDS_ON`]->(b)" in c for c in calls)

    def test_relationship_to_an_unextracted_entity_is_skipped(self) -> None:
        store = _mock_store()
        extraction = ExtractionResult(
            entities=[ExtractedEntity(name="Xenon", type="Concept")],
            relationships=[
                ExtractedRelationship(source="Xenon", relation="DEPENDS_ON", target="Some Unlisted Thing"),
            ],
        )
        with (
            mock.patch("agentx.graphrag.ingest.get_embeddings", return_value=None),
            mock.patch("agentx.graphrag.ingest.extract_entities", return_value=extraction),
        ):
            result = ingest_texts(["Xenon."], source_document="doc.md", store=store, config=_CFG)

        # entities_ingested still counts what the extractor returned; the dangling relationship
        # is silently dropped rather than written against a nonexistent id.
        assert result == IngestResult(1, 1, 1)
        calls = _cypher_calls(store)
        assert not any("[:`DEPENDS_ON`]" in c for c in calls)

    def test_unsafe_entity_type_cannot_inject_cypher(self) -> None:
        store = _mock_store()
        extraction = ExtractionResult(
            entities=[ExtractedEntity(name="Evil", type="X`}) DETACH DELETE n //")],
        )
        with (
            mock.patch("agentx.graphrag.ingest.get_embeddings", return_value=None),
            mock.patch("agentx.graphrag.ingest.extract_entities", return_value=extraction),
        ):
            ingest_texts(["Evil text."], source_document="doc.md", store=store, config=_CFG)

        calls = _cypher_calls(store)
        assert not any("DETACH DELETE" in c for c in calls)
        assert any("SET e:`XDETACHDELETEn`" in c for c in calls)


class TestIngestFiles:
    def test_aggregates_results_across_files(self) -> None:
        store = _mock_store()
        with (
            mock.patch("agentx.rag.loaders.load_document") as load_document,
            mock.patch("agentx.graphrag.ingest.get_embeddings", return_value=None),
            mock.patch("agentx.graphrag.ingest.extract_entities", return_value=ExtractionResult()),
        ):
            load_document.side_effect = [["Text from file one."], ["Text from file two."]]
            result = ingest_files(["a.txt", "b.txt"], store=store, config=_CFG)

        assert result == IngestResult(2, 0, 0)
        assert load_document.call_count == 2

    def test_a_failing_file_is_skipped_not_fatal(self) -> None:
        store = _mock_store()
        with (
            mock.patch("agentx.rag.loaders.load_document") as load_document,
            mock.patch("agentx.graphrag.ingest.get_embeddings", return_value=None),
            mock.patch("agentx.graphrag.ingest.extract_entities", return_value=ExtractionResult()),
        ):
            load_document.side_effect = [RuntimeError("corrupt file"), ["Text from the good file."]]
            result = ingest_files(["bad.pdf", "good.txt"], store=store, config=_CFG)

        assert result == IngestResult(1, 0, 0)


class TestIngestDirectory:
    def test_aggregates_results_across_documents(self) -> None:
        store = _mock_store()
        with (
            mock.patch("agentx.rag.loaders.load_directory") as load_directory,
            mock.patch("agentx.graphrag.ingest.get_embeddings", return_value=None),
            mock.patch("agentx.graphrag.ingest.extract_entities", return_value=ExtractionResult()),
        ):
            load_directory.return_value = {
                "doc1.md": ["Text from doc one."],
                "doc2.md": ["Text from doc two."],
            }
            result = ingest_directory("some/dir", store=store, config=_CFG)

        assert result == IngestResult(2, 0, 0)
