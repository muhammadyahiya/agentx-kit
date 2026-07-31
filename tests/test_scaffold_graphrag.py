"""Scaffolder tests for the `agentx new --rag-backend graph` (GraphRAG) option."""
from __future__ import annotations

import json
import py_compile

from agentx.scaffold import AgentSpec, ProjectSpec, generate_project
from agentx.scaffold.generator import _extras


def _spec(**kw) -> ProjectSpec:
    base = dict(
        name="graph-bot", provider="openai", framework="langgraph", create_venv=False,
        domain="none",  # avoid accidental domain-keyword inference in these tests
    )
    base.update(kw)
    return ProjectSpec(**base)


def _compile_tree(root):
    files = list(root.glob("**/*.py"))
    assert files, "no python files generated"
    for f in files:
        py_compile.compile(str(f), doraise=True)
    return files


class TestExtras:
    def test_graph_backend_adds_graphrag_extra_not_rag(self) -> None:
        s = _spec(use_rag=True, rag_backend="graph")
        extras = _extras(s)
        assert "graphrag" in extras
        assert "rag" not in extras

    def test_vector_backend_still_adds_rag_extra(self) -> None:
        s = _spec(use_rag=True, rag_backend="vector")
        extras = _extras(s)
        assert "rag" in extras
        assert "graphrag" not in extras

    def test_graph_backend_with_observability_adds_opik(self) -> None:
        s = _spec(use_rag=True, rag_backend="graph", observability=True)
        extras = _extras(s)
        assert "opik" in extras
        assert "observability" in extras

    def test_graph_backend_without_observability_skips_opik(self) -> None:
        s = _spec(use_rag=True, rag_backend="graph", observability=False)
        assert "opik" not in _extras(s)

    def test_faiss_extra_is_vector_backend_only(self) -> None:
        s = _spec(use_rag=True, rag_backend="graph", vector_store="faiss")
        # vector_store is irrelevant to the graph backend (Neo4j has its own vector index).
        assert "faiss" not in _extras(s)


class TestDefaults:
    def test_rag_backend_defaults_to_vector(self) -> None:
        assert ProjectSpec(name="x").rag_backend == "vector"


class TestGenerateGraphBackend:
    def test_full_generation(self, tmp_path) -> None:
        s = _spec(use_rag=True, rag_backend="graph")
        result = generate_project(s, tmp_path / "graph-bot", overwrite=True)
        root = result.target_dir

        # Graph-backend files exist; vector-backend files do not.
        assert (root / "src/graph_bot/utils/graph_rag.py").exists()
        assert (root / "src/graph_bot/utils/graph_retriever.py").exists()
        assert (root / "src/graph_bot/utils/embeddings.py").exists()  # shared by both backends
        assert not (root / "src/graph_bot/utils/rag.py").exists()
        assert not (root / "src/graph_bot/utils/retriever.py").exists()

        _compile_tree(root)

        # pyproject wires the graphrag extra, not rag/faiss.
        pyproject = (root / "pyproject.toml").read_text()
        assert "graphrag" in pyproject
        assert '"rag"' not in pyproject

        # tools.py wires the GraphRAG tool.
        tools_src = (root / "src/graph_bot/utils/tools.py").read_text()
        assert "get_graphrag_tool" in tools_src
        assert "get_knowledge_tool" not in tools_src

        # Manifest records the chosen backend.
        manifest = json.loads((root / "agentx.json").read_text())
        assert manifest["features"]["rag_backend"] == "graph"
        assert manifest["features"]["vector_store"] is None  # not meaningful for graph backend

        # The refined system prompt was seeded, placeholders intact, and it's user-editable.
        prompts = json.loads((root / "prompts.json").read_text())
        seeded = prompts["agents"]["assistant"]["system_prompt"]
        assert "{graph_schema}" in seeded
        assert "{vector_context}" in seeded
        assert "{graph_context}" in seeded
        assert "knowledge-graph-augmented" in seeded.lower()

    def test_env_example_documents_neo4j_settings(self, tmp_path) -> None:
        s = _spec(use_rag=True, rag_backend="graph")
        result = generate_project(s, tmp_path / "graph-bot", overwrite=True)
        env_example = (result.target_dir / ".env.example").read_text()
        assert "NEO4J_URI" in env_example
        assert "NEO4J_USERNAME" in env_example
        assert "NEO4J_PASSWORD" in env_example

    def test_opik_env_hint_only_appears_with_observability(self, tmp_path) -> None:
        s = _spec(use_rag=True, rag_backend="graph", observability=True)
        result = generate_project(s, tmp_path / "graph-bot", overwrite=True)
        env_example = (result.target_dir / ".env.example").read_text()
        assert "OPIK_API_KEY" in env_example

    def test_custom_system_prompt_is_not_overridden(self, tmp_path) -> None:
        s = _spec(
            use_rag=True, rag_backend="graph",
            agents=[AgentSpec(name="assistant", system_prompt="You are my custom bot.")],
        )
        result = generate_project(s, tmp_path / "graph-bot", overwrite=True)
        prompts = json.loads((result.target_dir / "prompts.json").read_text())
        assert prompts["agents"]["assistant"]["system_prompt"] == "You are my custom bot."

    def test_domain_prompt_takes_priority_when_both_apply(self, tmp_path) -> None:
        # No explicit domain="none" here — let domain inference run (name matches "legal").
        s = _spec(name="legal-graph-bot", use_rag=True, rag_backend="graph", domain="")
        result = generate_project(s, tmp_path / "legal-graph-bot", overwrite=True)
        prompts = json.loads((result.target_dir / "prompts.json").read_text())
        seeded = prompts["agents"]["assistant"]["system_prompt"]
        assert "legal" in seeded.lower()
        assert "{graph_schema}" not in seeded  # the domain prompt won, not the GraphRAG one


class TestGenerateVectorBackendUnaffected:
    def test_vector_backend_generation_is_unchanged(self, tmp_path) -> None:
        s = _spec(use_rag=True, rag_backend="vector")
        result = generate_project(s, tmp_path / "graph-bot", overwrite=True)
        root = result.target_dir
        assert (root / "src/graph_bot/utils/rag.py").exists()
        assert (root / "src/graph_bot/utils/retriever.py").exists()
        assert not (root / "src/graph_bot/utils/graph_rag.py").exists()
        _compile_tree(root)
        tools_src = (root / "src/graph_bot/utils/tools.py").read_text()
        assert "get_knowledge_tool" in tools_src
        assert "get_graphrag_tool" not in tools_src
