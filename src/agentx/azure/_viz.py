"""Visualize *what got provisioned* as a DAG.

The bootstrap produces a small, fixed-shape dependency graph — subscription →
resource group → app registration → service principal → role assignment, plus
the credential and the emitted ``.env``. This module turns a
:class:`~agentx.azure.bootstrap.BootstrapPlan` or
:class:`~agentx.azure.bootstrap.BootstrapResult` into that graph and renders it
as Mermaid, Graphviz DOT, a terminal tree, or HTML.

The HTML path is where this plugs into the wider OptimumAI ecosystem: if
``optimumai`` is installed, we hand the graph to its ``optimumai.circuit``
renderer (the same "electrical circuit" view it uses for computation graphs) so
a provisioning run shows up in the exact same visual language as everything
else OptimumAI draws. Without ``optimumai`` we fall back to a self-contained
HTML/SVG string, so the feature never hard-depends on it.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from .bootstrap import BootstrapPlan, BootstrapResult

VizFormat = Literal["mermaid", "dot", "terminal", "html"]

# node kind -> (fill, stroke) for DOT/HTML; also used as a Mermaid class.
_KIND_COLORS: dict[str, tuple[str, str]] = {
    "subscription": ("#eef2ff", "#6366f1"),
    "resource-group": ("#ecfeff", "#06b6d4"),
    "app-registration": ("#f0fdf4", "#22c55e"),
    "service-principal": ("#fefce8", "#eab308"),
    "role-assignment": ("#fff7ed", "#f97316"),
    "federated-credential": ("#faf5ff", "#a855f7"),
    "client-secret": ("#fef2f2", "#ef4444"),
    "env": ("#f8fafc", "#64748b"),
}


@dataclass
class VizNode:
    id: str
    label: str
    kind: str


@dataclass
class ProvisionGraph:
    nodes: list[VizNode] = field(default_factory=list)
    edges: list[tuple[str, str]] = field(default_factory=list)

    def add(self, node_id: str, label: str, kind: str) -> str:
        self.nodes.append(VizNode(node_id, label, kind))
        return node_id

    def link(self, src: str, dst: str) -> None:
        self.edges.append((src, dst))


# --------------------------------------------------------------------------- #
# build
# --------------------------------------------------------------------------- #
def build_provision_graph(source: "BootstrapPlan | BootstrapResult") -> ProvisionGraph:
    """Build the provisioning DAG from a plan or a completed result.

    A *result* labels nodes with the real ids that were created; a *plan*
    labels them with what *would* be created (prefixed so the difference is
    obvious in a dry-run render).
    """
    plan = getattr(source, "plan", source)  # BootstrapResult carries .plan
    result = source if hasattr(source, "executed") else None
    done = bool(result and getattr(result, "executed", False))

    def val(actual: str | None, fallback: str) -> str:
        return actual if (done and actual) else fallback

    g = ProvisionGraph()
    sub = g.add("sub", f"Subscription\n{_short(plan.subscription_id)}", "subscription")
    rg = g.add("rg", f"Resource Group\n{plan.resource_group}\n({plan.location})", "resource-group")
    app = g.add("app", f"App Registration\n{plan.app_display_name}\n{val(getattr(result, 'app_id', None), 'appId: pending')}", "app-registration")
    sp = g.add("sp", f"Service Principal\n{val(getattr(result, 'sp_object_id', None), 'objectId: pending')}", "service-principal")
    ra = g.add("ra", f"Role Assignment\n{plan.role}\n(scoped to RG)", "role-assignment")

    g.link(sub, rg)
    g.link(app, sp)
    g.link(rg, ra)
    g.link(sp, ra)

    if plan.credential_mode == "federated":
        cred = g.add("cred", f"Federated Credential\n{plan.github_subject or 'OIDC'}", "federated-credential")
    else:
        expiry = getattr(result, "secret_expiry", None)
        cred = g.add("cred", f"Client Secret\n(local dev{f', exp {_short(expiry)}' if expiry else ''})", "client-secret")
    g.link(app, cred)

    env = g.add("env", ".env\n(AZURE_CLIENT_ID, …)", "env")
    g.link(cred, env)
    g.link(ra, env)
    return g


# --------------------------------------------------------------------------- #
# renderers
# --------------------------------------------------------------------------- #
def to_mermaid(g: ProvisionGraph) -> str:
    lines = ["flowchart LR"]
    for n in g.nodes:
        label = n.label.replace("\n", "<br/>").replace('"', "'")
        lines.append(f'  {n.id}["{label}"]:::{_mermaid_class(n.kind)}')
    for src, dst in g.edges:
        lines.append(f"  {src} --> {dst}")
    for kind, (fill, stroke) in _KIND_COLORS.items():
        lines.append(f"  classDef {_mermaid_class(kind)} fill:{fill},stroke:{stroke},stroke-width:2px;")
    return "\n".join(lines)


def to_dot(g: ProvisionGraph) -> str:
    lines = [
        "digraph provision {",
        "  rankdir=LR;",
        '  node [shape=box, style="rounded,filled", fontname="Helvetica"];',
        '  edge [color="#94a3b8"];',
    ]
    for n in g.nodes:
        fill, stroke = _KIND_COLORS.get(n.kind, ("#ffffff", "#000000"))
        label = n.label.replace("\n", "\\n").replace('"', '\\"')
        lines.append(f'  "{n.id}" [label="{label}", fillcolor="{fill}", color="{stroke}"];')
    for src, dst in g.edges:
        lines.append(f'  "{src}" -> "{dst}";')
    lines.append("}")
    return "\n".join(lines)


def to_terminal(g: ProvisionGraph, console: Any = None) -> None:
    from rich.console import Console
    from rich.table import Table

    con = console or Console()
    children: dict[str, list[str]] = {}
    for src, dst in g.edges:
        children.setdefault(src, []).append(dst)
    by_id = {n.id: n for n in g.nodes}

    table = Table(title="Provisioned identity — dependency DAG", header_style="bold")
    table.add_column("resource", style="bold")
    table.add_column("detail")
    table.add_column("feeds", style="dim")
    for n in g.nodes:
        detail = " · ".join(n.label.split("\n")[1:]) or n.kind
        feeds = ", ".join(by_id[c].label.split("\n")[0] for c in children.get(n.id, []))
        table.add_row(n.label.split("\n")[0], detail, feeds or "—")
    con.print(table)


def to_html(g: ProvisionGraph, out: str | Path) -> Path:
    """Write an HTML view of the DAG. Uses ``optimumai.circuit`` when available."""
    target = Path(out)
    flow = _to_optimumai_flowgraph(g)
    if flow is not None:
        from optimumai.circuit.render import to_html as _optimumai_html  # type: ignore

        _optimumai_html(flow, str(target))
        return target
    target.write_text(_fallback_html(g))
    return target


def render(source: "BootstrapPlan | BootstrapResult", fmt: VizFormat = "mermaid", out: str | Path | None = None) -> str | None:
    """Render ``source`` in ``fmt``. Returns the string for text formats; writes a file for ``html``."""
    g = build_provision_graph(source)
    if fmt == "mermaid":
        return to_mermaid(g)
    if fmt == "dot":
        return to_dot(g)
    if fmt == "terminal":
        to_terminal(g)
        return None
    if fmt == "html":
        if out is None:
            raise ValueError("html format requires out=<path>")
        to_html(g, out)
        return None
    raise ValueError(f"unknown viz format {fmt!r}")


# --------------------------------------------------------------------------- #
# optimumai bridge
# --------------------------------------------------------------------------- #
def _to_optimumai_flowgraph(g: ProvisionGraph) -> Any:
    """Map the provision DAG onto an ``optimumai.circuit.FlowGraph``, or ``None``.

    OptimumAI's circuit view was built for computation graphs (each wire carries
    a forward ``data`` and backward ``grad`` number). We reuse it as-is: every
    resource becomes a value node whose ``data`` is its provisioning order, so
    the circuit renderer draws the bootstrap in the same visual language it uses
    for everything else. Returns ``None`` if ``optimumai`` isn't installed.
    """
    try:
        from optimumai.circuit.graph import FlowGraph, FlowNode  # type: ignore
    except ImportError:
        return None

    fg = FlowGraph()
    for order, n in enumerate(g.nodes):
        fg.nodes.append(
            FlowNode(
                id=n.id,
                label=n.label.split("\n")[0],
                data=float(order),
                grad=0.0,
                op=n.kind,
                is_op=False,
            )
        )
    fg.edges.extend(g.edges)
    return fg


def _fallback_html(g: ProvisionGraph) -> str:
    """Self-contained HTML (Mermaid via CDN) for when optimumai isn't installed."""
    mermaid = to_mermaid(g)
    return (
        "<!doctype html><html><head><meta charset='utf-8'>"
        "<title>agentx azure bootstrap — provisioned DAG</title>"
        "<script src='https://cdn.jsdelivr.net/npm/mermaid/dist/mermaid.min.js'></script>"
        "<script>mermaid.initialize({startOnLoad:true});</script>"
        "<style>body{font-family:Helvetica,Arial,sans-serif;margin:2rem;background:#fff;}"
        "h1{font-size:1.1rem;color:#334155;}</style></head>"
        "<body><h1>Provisioned identity — dependency DAG</h1>"
        f"<pre class='mermaid'>{mermaid}</pre></body></html>"
    )


def _mermaid_class(kind: str) -> str:
    return kind.replace("-", "_")


def _short(value: str | None, keep: int = 8) -> str:
    if not value:
        return "…"
    return value if len(value) <= keep + 3 else f"{value[:keep]}…"
