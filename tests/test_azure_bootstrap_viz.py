"""Unit tests for agentx.azure._viz — the provisioning DAG renderer."""
from __future__ import annotations

import pytest

from agentx.azure import _viz as viz
from agentx.azure.bootstrap import IdentityBootstrap

SUB = "11111111-1111-1111-1111-111111111111"


def _plan(**kw):
    kw.setdefault("github_repo", "org/demo")
    return IdentityBootstrap("demo", subscription_id=SUB, **kw).plan()


def test_build_graph_has_expected_nodes_and_edges():
    g = viz.build_provision_graph(_plan())
    kinds = {n.kind for n in g.nodes}
    assert kinds == {
        "subscription",
        "resource-group",
        "app-registration",
        "service-principal",
        "role-assignment",
        "federated-credential",
        "env",
    }
    # the RG and the SP both feed the role assignment
    assert ("rg", "ra") in g.edges
    assert ("sp", "ra") in g.edges
    assert ("app", "sp") in g.edges


def test_secret_mode_uses_client_secret_node():
    g = viz.build_provision_graph(_plan(credential_mode="secret", github_repo=None))
    assert any(n.kind == "client-secret" for n in g.nodes)


def test_mermaid_render_is_flowchart():
    out = viz.render(_plan(), "mermaid")
    assert out.startswith("flowchart LR")
    assert "classDef" in out


def test_dot_render_is_digraph():
    out = viz.render(_plan(), "dot")
    assert out.startswith("digraph provision")
    assert '"rg" -> "ra"' in out


def test_html_render_writes_file(tmp_path):
    out = tmp_path / "dag.html"
    viz.render(_plan(), "html", out)
    assert out.exists()
    assert out.stat().st_size > 0


def test_html_requires_out_path():
    with pytest.raises(ValueError, match="out"):
        viz.render(_plan(), "html")


def test_unknown_format_raises():
    with pytest.raises(ValueError, match="unknown viz format"):
        viz.render(_plan(), "svg")  # type: ignore[arg-type]


def test_optimumai_bridge_returns_none_when_absent(monkeypatch):
    """Without optimumai, the bridge degrades to None (self-contained HTML)."""
    import builtins

    real_import = builtins.__import__

    def blocked(name, *a, **k):
        if name.startswith("optimumai"):
            raise ImportError("no optimumai")
        return real_import(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", blocked)
    g = viz.build_provision_graph(_plan())
    assert viz._to_optimumai_flowgraph(g) is None
    # to_html still succeeds via the fallback
    html = viz._fallback_html(g)
    assert "mermaid" in html
