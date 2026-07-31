"""Tests for entity/relationship extraction (mocked LLMs — no live model calls)."""
from __future__ import annotations

from unittest import mock

from agentx.graphrag.entities import (
    ExtractedEntity,
    ExtractedRelationship,
    ExtractionResult,
    _parse_loose_json,
    extract_entities,
)


class TestExtractEntitiesEmptyInput:
    def test_empty_string_returns_empty_result_without_calling_llm(self) -> None:
        with mock.patch("agentx.graphrag.entities.structured_model") as structured:
            result = extract_entities("")
            assert result == ExtractionResult()
            structured.assert_not_called()

    def test_whitespace_only_returns_empty_result(self) -> None:
        with mock.patch("agentx.graphrag.entities.structured_model") as structured:
            result = extract_entities("   \n  ")
            assert result == ExtractionResult()
            structured.assert_not_called()


class TestExtractEntitiesStructuredPath:
    def test_returns_structured_output_directly(self) -> None:
        expected = ExtractionResult(
            entities=[ExtractedEntity(name="Ion Thruster", type="Concept")],
            relationships=[],
        )
        with mock.patch("agentx.graphrag.entities.structured_model") as structured:
            structured.return_value.invoke.return_value = expected

            result = extract_entities("Some text about ion thrusters.", provider="openai", model="gpt-4o-mini")

            assert result == expected
            structured.assert_called_once_with(ExtractionResult, "openai", "gpt-4o-mini")

    def test_coerces_a_plain_dict_return_value(self) -> None:
        with mock.patch("agentx.graphrag.entities.structured_model") as structured:
            structured.return_value.invoke.return_value = {
                "entities": [{"name": "Neo4j", "type": "Organisation"}],
                "relationships": [],
            }

            result = extract_entities("Neo4j is a graph database.")

            assert result.entities == [ExtractedEntity(name="Neo4j", type="Organisation")]


class TestExtractEntitiesFallbackPath:
    def test_falls_back_to_loose_json_when_structured_output_fails(self) -> None:
        with (
            mock.patch("agentx.graphrag.entities.structured_model") as structured,
            mock.patch("agentx.graphrag.entities.get_chat_model") as get_chat,
        ):
            structured.return_value.invoke.side_effect = RuntimeError("small model can't tool-call")
            fake_response = mock.MagicMock()
            fake_response.content = (
                '```json\n{"entities": [{"name": "Xenon", "type": "Concept"}], '
                '"relationships": [{"source": "Xenon", "relation": "RELATED_TO", "target": "Ion Thruster"}]}\n```'
            )
            get_chat.return_value.invoke.return_value = fake_response

            result = extract_entities("Xenon is used in ion thrusters.", provider="ollama", model="llama3.2")

            assert result.entities == [ExtractedEntity(name="Xenon", type="Concept")]
            assert result.relationships == [
                ExtractedRelationship(source="Xenon", relation="RELATED_TO", target="Ion Thruster")
            ]
            get_chat.assert_called_once_with("ollama", "llama3.2")

    def test_both_paths_failing_returns_empty_result_without_raising(self) -> None:
        with (
            mock.patch("agentx.graphrag.entities.structured_model") as structured,
            mock.patch("agentx.graphrag.entities.get_chat_model") as get_chat,
        ):
            structured.return_value.invoke.side_effect = RuntimeError("nope")
            get_chat.return_value.invoke.side_effect = RuntimeError("also nope")

            result = extract_entities("Some unparseable chunk.")

            assert result == ExtractionResult()

    def test_unparseable_json_in_fallback_returns_empty_result(self) -> None:
        with (
            mock.patch("agentx.graphrag.entities.structured_model") as structured,
            mock.patch("agentx.graphrag.entities.get_chat_model") as get_chat,
        ):
            structured.return_value.invoke.side_effect = RuntimeError("nope")
            fake_response = mock.MagicMock()
            fake_response.content = "I cannot extract entities from this."
            get_chat.return_value.invoke.return_value = fake_response

            result = extract_entities("Some text.")

            assert result == ExtractionResult()


class TestParseLooseJson:
    def test_bare_json_object(self) -> None:
        assert _parse_loose_json('{"entities": [], "relationships": []}') == {
            "entities": [], "relationships": [],
        }

    def test_json_wrapped_in_markdown_fence(self) -> None:
        content = '```json\n{"entities": [], "relationships": []}\n```'
        assert _parse_loose_json(content) == {"entities": [], "relationships": []}

    def test_bare_fence_without_json_tag(self) -> None:
        content = '```\n{"entities": [], "relationships": []}\n```'
        assert _parse_loose_json(content) == {"entities": [], "relationships": []}

    def test_non_string_content_returns_none(self) -> None:
        assert _parse_loose_json(["not", "a", "string"]) is None
        assert _parse_loose_json(None) is None

    def test_no_braces_returns_none(self) -> None:
        assert _parse_loose_json("no json here") is None

    def test_invalid_json_returns_none(self) -> None:
        assert _parse_loose_json("{not valid json}") is None

    def test_ignores_prose_before_and_after_the_object(self) -> None:
        content = 'Here is the result:\n{"entities": [], "relationships": []}\nHope that helps!'
        assert _parse_loose_json(content) == {"entities": [], "relationships": []}
