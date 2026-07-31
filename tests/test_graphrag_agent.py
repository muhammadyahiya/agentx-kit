"""Tests for the GraphRAG LangGraph agent (mocked retrieval/LLM — no live services)."""
from __future__ import annotations

import asyncio
from unittest import mock

from langchain_core.messages import SystemMessage

from agentx.graphrag.agent import GraphRAGAgent, GraphRAGAnswer
from agentx.graphrag.retrieval import GraphPath, RetrievalContext, VectorHit
from agentx.memory.store import ConversationMemory
from agentx.graphrag.store import Neo4jGraphStore


def _system_message_content(llm_mock) -> str:
    messages = llm_mock.invoke.call_args.args[0]
    system = next(m for m in messages if isinstance(m, SystemMessage))
    return system.content


def _mock_store() -> Neo4jGraphStore:
    return mock.create_autospec(Neo4jGraphStore, instance=True)


class TestAskVectorIntent:
    def test_happy_path_renders_vector_context_and_no_graph_results(self) -> None:
        context = RetrievalContext(
            intent="vector",
            vector_hits=[
                VectorHit(
                    chunk_id="c1", text="Xenon is a noble gas.", score=0.9,
                    page_number=3, section="Propellants", heading="Xenon", source_document="ep.md",
                )
            ],
            graph_path=None,
        )
        with (
            mock.patch("agentx.graphrag.agent.retrieve", return_value=context) as retrieve_mock,
            mock.patch("agentx.graphrag.agent.get_chat_model") as get_chat,
        ):
            get_chat.return_value.invoke.return_value = mock.MagicMock(content="Xenon is a noble gas used as propellant.")

            agent = GraphRAGAgent(store=_mock_store())
            result = agent.ask("What is xenon?")

        assert isinstance(result, GraphRAGAnswer)
        assert result.answer == "Xenon is a noble gas used as propellant."
        assert result.intent == "vector"
        assert result.vector_hits == context.vector_hits
        assert result.graph_path is None
        retrieve_mock.assert_called_once()

        system_text = _system_message_content(get_chat.return_value)
        assert "ep.md" in system_text and "p.3" in system_text and "Xenon is a noble gas." in system_text
        assert "(no graph results)" in system_text


class TestAskGraphIntent:
    def test_renders_graph_context_and_no_vector_results(self) -> None:
        context = RetrievalContext(
            intent="graph",
            vector_hits=[],
            graph_path=GraphPath(
                cypher="MATCH (a)-[:DEPENDS_ON]->(b) RETURN a.name, b.name",
                records=[{"a.name": "Xenon", "b.name": "Ion Thruster"}],
            ),
        )
        with (
            mock.patch("agentx.graphrag.agent.retrieve", return_value=context),
            mock.patch("agentx.graphrag.agent.get_chat_model") as get_chat,
        ):
            get_chat.return_value.invoke.return_value = mock.MagicMock(
                content="Xenon --[DEPENDS_ON]--> Ion Thruster."
            )

            agent = GraphRAGAgent(store=_mock_store())
            result = agent.ask("How does Xenon connect to Ion Thruster?")

        assert result.intent == "graph"
        system_text = _system_message_content(get_chat.return_value)
        assert "(no vector results)" in system_text
        assert "MATCH (a)-[:DEPENDS_ON]->(b)" in system_text
        assert "Xenon" in system_text and "Ion Thruster" in system_text


class TestAskHybridIntent:
    def test_renders_both_contexts(self) -> None:
        context = RetrievalContext(
            intent="hybrid",
            vector_hits=[VectorHit(chunk_id="c1", text="Some passage.", score=0.5)],
            graph_path=GraphPath(cypher="MATCH (n) RETURN n", records=[{"n.name": "Thing"}]),
        )
        with (
            mock.patch("agentx.graphrag.agent.retrieve", return_value=context),
            mock.patch("agentx.graphrag.agent.get_chat_model") as get_chat,
        ):
            get_chat.return_value.invoke.return_value = mock.MagicMock(content="Combined answer.")

            agent = GraphRAGAgent(store=_mock_store())
            result = agent.ask("Explain X and how it relates to Y")

        assert result.intent == "hybrid"
        system_text = _system_message_content(get_chat.return_value)
        assert "Some passage." in system_text
        assert "MATCH (n) RETURN n" in system_text
        assert "(no vector results)" not in system_text
        assert "(no graph results)" not in system_text


class TestMemory:
    def test_prior_turns_are_included_on_the_next_ask(self) -> None:
        empty_context = RetrievalContext(intent="vector", vector_hits=[], graph_path=None)
        with (
            mock.patch("agentx.graphrag.agent.retrieve", return_value=empty_context),
            mock.patch("agentx.graphrag.agent.get_chat_model") as get_chat,
        ):
            get_chat.return_value.invoke.side_effect = [
                mock.MagicMock(content="First answer."),
                mock.MagicMock(content="Second answer."),
            ]
            agent = GraphRAGAgent(store=_mock_store(), memory=ConversationMemory())

            agent.ask("First question?")
            agent.ask("Second question?")

        second_call_messages = get_chat.return_value.invoke.call_args_list[1].args[0]
        contents = [getattr(m, "content", "") for m in second_call_messages]
        assert "First question?" in contents
        assert "First answer." in contents
        assert "Second question?" in contents

    def test_no_memory_by_default(self) -> None:
        empty_context = RetrievalContext(intent="vector", vector_hits=[], graph_path=None)
        with (
            mock.patch("agentx.graphrag.agent.retrieve", return_value=empty_context),
            mock.patch("agentx.graphrag.agent.get_chat_model") as get_chat,
        ):
            get_chat.return_value.invoke.side_effect = [
                mock.MagicMock(content="First answer."),
                mock.MagicMock(content="Second answer."),
            ]
            agent = GraphRAGAgent(store=_mock_store())

            agent.ask("First question?")
            agent.ask("Second question?")

        second_call_messages = get_chat.return_value.invoke.call_args_list[1].args[0]
        # Only the system message + this turn's HumanMessage — no leaked prior turn.
        assert len(second_call_messages) == 2


class TestAsyncAsk:
    def test_aask_returns_the_same_shape_as_ask(self) -> None:
        context = RetrievalContext(intent="vector", vector_hits=[], graph_path=None)
        with (
            mock.patch("agentx.graphrag.agent.retrieve", return_value=context),
            mock.patch("agentx.graphrag.agent.get_chat_model") as get_chat,
        ):
            get_chat.return_value.invoke.return_value = mock.MagicMock(content="Async answer.")

            agent = GraphRAGAgent(store=_mock_store())
            result = asyncio.run(agent.aask("A question?"))

        assert isinstance(result, GraphRAGAnswer)
        assert result.answer == "Async answer."


class TestCreateClassmethod:
    def test_builds_a_default_store_when_not_given(self) -> None:
        with (
            mock.patch("agentx.graphrag.agent.Neo4jGraphStore") as store_cls,
            mock.patch("agentx.graphrag.agent.retrieve", return_value=RetrievalContext(intent="vector")),
            mock.patch("agentx.graphrag.agent.get_chat_model") as get_chat,
        ):
            get_chat.return_value.invoke.return_value = mock.MagicMock(content="ok")
            agent = GraphRAGAgent.create()
            agent.ask("hi")

        store_cls.assert_called_once_with()

    def test_uses_the_given_store_when_provided(self) -> None:
        store = _mock_store()
        with mock.patch("agentx.graphrag.agent.Neo4jGraphStore") as store_cls:
            GraphRAGAgent.create(store=store)
            store_cls.assert_not_called()

    def test_memory_true_enables_conversation_memory(self) -> None:
        empty_context = RetrievalContext(intent="vector", vector_hits=[], graph_path=None)
        with (
            mock.patch("agentx.graphrag.agent.retrieve", return_value=empty_context),
            mock.patch("agentx.graphrag.agent.get_chat_model") as get_chat,
        ):
            get_chat.return_value.invoke.side_effect = [
                mock.MagicMock(content="A1"), mock.MagicMock(content="A2"),
            ]
            agent = GraphRAGAgent.create(store=_mock_store(), memory=True)
            agent.ask("Q1")
            agent.ask("Q2")

        second_call_messages = get_chat.return_value.invoke.call_args_list[1].args[0]
        assert len(second_call_messages) > 2  # system + prior turn(s) + this turn
