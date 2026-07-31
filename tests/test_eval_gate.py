"""GraphRAG golden Q&A eval gate — run on every PR (part of the normal `pytest` sweep).

Named ``test_eval_gate.py`` rather than the design notes' literal ``eval_gate.py`` so pytest's
default discovery (``testpaths = ["tests"]``, default ``test_*.py`` pattern — see pyproject.toml)
actually picks it up; a bare ``eval_gate.py`` would silently never run in CI, defeating the
"pytest eval gate... run against every PR before merge" goal it exists for.

Scope, honestly stated: this gate is fast and deterministic because it runs against a MOCKED
retrieval/LLM pipeline (this repo's established idiom — see tests/test_azure_templates_rag.py —
never a live database or model). It is a **structural regression gate**: did the intent router
send this question down the expected leg, and does the (mocked) answer contain the expected key
fact from its context? It is not a judgment of live model quality — that needs a real LLM and
belongs in a separate, explicitly-invoked CI job (e.g. behind an OPIK_API_KEY / live-provider
check), not this fast default-branch gate.
"""
from __future__ import annotations

from unittest import mock

import pytest

from agentx.graphrag.agent import GraphRAGAgent
from agentx.graphrag.observability import score_answer
from agentx.graphrag.retrieval import GraphPath, RetrievalContext, VectorHit
from agentx.graphrag.store import Neo4jGraphStore

GOLDEN_CASES = [
    {
        "id": "single-concept-vector",
        "question": "What is xenon?",
        "expected_intent": "vector",
        "context": RetrievalContext(
            intent="vector",
            vector_hits=[
                VectorHit(
                    chunk_id="c1", text="Xenon is a noble gas used as ion-thruster propellant.",
                    score=0.9, source_document="ep.md", page_number=1, section="Propellants", heading="Xenon",
                )
            ],
            graph_path=None,
        ),
        "mock_answer": "Xenon is a noble gas used as ion-thruster propellant [ep.md, p.1, Propellants].",
        "expect_in_answer": "noble gas",
    },
    {
        "id": "multi-hop-graph-only",
        "question": "How does Xenon connect to Ion Thruster?",
        "expected_intent": "graph",
        "context": RetrievalContext(
            intent="graph",
            vector_hits=[],
            graph_path=GraphPath(
                cypher="MATCH (a)-[:DEPENDS_ON]->(b) RETURN a.name, b.name",
                records=[{"a.name": "Xenon", "b.name": "Ion Thruster"}],
            ),
        ),
        "mock_answer": "Xenon --[DEPENDS_ON]--> Ion Thruster.",
        "expect_in_answer": "DEPENDS_ON",
    },
    {
        "id": "concept-plus-relationships-hybrid",
        "question": "Explain Xenon and how it relates to Ion Thruster",
        "expected_intent": "hybrid",
        "context": RetrievalContext(
            intent="hybrid",
            vector_hits=[VectorHit(chunk_id="c2", text="Xenon has high atomic mass.", score=0.8)],
            graph_path=GraphPath(
                cypher="MATCH (a)-[:RELATED_TO]->(b) RETURN a.name, b.name",
                records=[{"a.name": "Xenon", "b.name": "Ion Thruster"}],
            ),
        ),
        "mock_answer": "Xenon has high atomic mass and --[RELATED_TO]--> Ion Thruster.",
        "expect_in_answer": "high atomic mass",
    },
]


@pytest.mark.parametrize("case", GOLDEN_CASES, ids=[c["id"] for c in GOLDEN_CASES])
def test_golden_qa_case(case: dict) -> None:
    with (
        mock.patch("agentx.graphrag.agent.retrieve", return_value=case["context"]),
        mock.patch("agentx.graphrag.agent.get_chat_model") as get_chat,
    ):
        get_chat.return_value.invoke.return_value = mock.MagicMock(content=case["mock_answer"])
        agent = GraphRAGAgent(store=mock.create_autospec(Neo4jGraphStore, instance=True))

        result = agent.ask(case["question"])

    assert result.intent == case["expected_intent"], (
        f"{case['id']}: expected intent {case['expected_intent']!r}, router chose {result.intent!r}"
    )
    assert case["expect_in_answer"] in result.answer, (
        f"{case['id']}: expected {case['expect_in_answer']!r} in the answer, got {result.answer!r}"
    )
    # score_answer must never raise, whether or not Opik is installed in the CI runner.
    assert set(result.scores) == {"answer_relevance", "context_precision", "hallucination"}


def test_opik_scoring_never_raises_regardless_of_environment() -> None:
    """Opik isn't installed by default; the eval hook must degrade to None, never crash the gate."""
    scores = score_answer("q", "a", "some context")

    assert set(scores) == {"answer_relevance", "context_precision", "hallucination"}
