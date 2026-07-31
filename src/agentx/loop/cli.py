"""``agentx loop …`` — Loop Engineering commands (Typer sub-app).

Wired into the root CLI via ``app.add_typer(loop_app, name="loop")``.
"""
from __future__ import annotations

import json
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

loop_app = typer.Typer(
    help="Loop Engineering — design systems that prompt agents, not prompts to agents.",
    no_args_is_help=True,
)
console = Console()

_PATTERNS = ["equity-research", "daily-triage", "pr-babysitter", "ci-sweeper", "goal-driven"]


@loop_app.command("new")
def loop_new(
    pattern: str = typer.Option(None, "--pattern", help=f"One of: {', '.join(_PATTERNS)}"),
    name: str = typer.Option(None, "--name", help="Loop name (directory + package base)."),
    trigger: str = typer.Option("manual", "--trigger", help="manual|cron|webhook|watch"),
    schedule: str = typer.Option(None, "--schedule", help="Cron expression (if trigger=cron)."),
    maker_model: str = typer.Option("claude-sonnet-4-6", "--maker-model"),
    checker_model: str = typer.Option("claude-haiku-4-5", "--checker-model"),
    autonomy_tier: str = typer.Option("L2", "--autonomy-tier", help="L1|L2|L3"),
    output_dir: str = typer.Option(None, "--output-dir", help="Where to create the project."),
    yes: bool = typer.Option(False, "--yes", help="Non-interactive (use defaults/flags)."),
    overwrite: bool = typer.Option(False, "--overwrite", help="Overwrite a non-empty target."),
):
    """Scaffold a new loop project."""
    from .scaffold import scaffold_loop

    if pattern and pattern not in _PATTERNS:
        console.print(f"[red]Unknown pattern {pattern!r}. Choose from: {', '.join(_PATTERNS)}[/red]")
        raise typer.Exit(1)
    try:
        result = scaffold_loop(
            pattern=pattern, name=name, trigger=trigger, schedule=schedule,
            maker_model=maker_model, checker_model=checker_model, autonomy_tier=autonomy_tier,
            interactive=not yes, output_dir=output_dir, overwrite=overwrite,
        )
    except FileExistsError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1) from exc
    console.print(f"[green]✓ created loop project at[/green] {result['target_dir']}")
    console.print("[dim]Next: cp .env.example .env · uv sync · agentx loop run --naive · agentx loop run[/dim]")


@loop_app.command("run")
def loop_run(
    ticker: str = typer.Option(None, "--ticker", "--subject", help="Run against one subject."),
    watchlist: bool = typer.Option(False, "--watchlist", help="Run over .loop/watchlist.txt."),
    pattern: str = typer.Option(None, "--pattern", help="Run a built-in pattern instead of ./LOOP.md."),
    naive: bool = typer.Option(False, "--naive", help="Baseline: one prompt, no evidence, no checker."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Gather evidence + plan, write nothing."),
    evidence: bool = typer.Option(False, "--evidence", help="Show raw tool output, no LLM."),
):
    """Execute one iteration (or the whole watchlist) now."""
    from .runner import run_loop

    subjects = None
    if watchlist:
        wl = Path(".loop/watchlist.txt")
        if wl.exists():
            subjects = [ln.strip() for ln in wl.read_text().splitlines() if ln.strip()]
        else:
            console.print("[yellow].loop/watchlist.txt not found — running once.[/yellow]")
    elif ticker:
        subjects = [ticker]

    try:
        summary = run_loop(subjects=subjects, naive=naive, dry_run=dry_run, evidence_only=evidence, pattern=pattern)
    except FileNotFoundError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1) from exc
    if summary.get("mode") == "run":
        console.print(f"[bold]{summary['approved']}/{summary['total']} approved[/bold]")


@loop_app.command("status")
def loop_status():
    """Show STATE.md (last run, budget, iteration history)."""
    state_md = Path(".loop/STATE.md")
    if not state_md.exists():
        console.print("[red]No .loop/STATE.md yet. Run `agentx loop run` first.[/red]")
        raise typer.Exit(1)
    console.print(state_md.read_text())


@loop_app.command("audit")
def loop_audit(suggest: bool = typer.Option(False, "--suggest", help="Print remediation steps.")):
    """Score this loop against the 7 Loop Readiness Principles."""
    from .audit import score_from_directory

    if not Path("LOOP.md").exists():
        console.print("[red]No LOOP.md here. Run inside a loop project.[/red]")
        raise typer.Exit(1)
    result = score_from_directory(suggest=suggest)
    table = Table(title="Loop Readiness Audit", show_header=True)
    table.add_column("Principle", style="cyan")
    table.add_column("Score", justify="center")
    table.add_column("Notes")
    for item in result["principles"]:
        style = "green" if item["score"] == 2 else ("yellow" if item["score"] == 1 else "red")
        table.add_row(item["name"], f"[{style}]{item['score']}/2[/{style}]", item["notes"])
    console.print(table)
    ready = "✓ Loop-ready" if result["loop_ready"] else "✗ Not loop-ready"
    console.print(f"\nTotal: [bold]{result['total']}/{result['max']}[/bold]  {ready}")
    for s in result.get("suggestions", []):
        console.print(f"  · [yellow]{s}[/yellow]")


@loop_app.command("cost")
def loop_cost(dry_run: bool = typer.Option(False, "--dry-run")):
    """Estimate token + dollar cost for one loop run."""
    from .audit import estimate_cost_from_directory

    if not Path("LOOP.md").exists():
        console.print("[red]No LOOP.md here. Run inside a loop project.[/red]")
        raise typer.Exit(1)
    console.print_json(data=estimate_cost_from_directory(dry_run=dry_run))


@loop_app.command("logs")
def loop_logs(last: int = typer.Option(10, "--last", help="Number of iterations to show.")):
    """Tail the iteration run log."""
    log = Path(".loop/run-log.jsonl")
    if not log.exists():
        console.print("[red]No .loop/run-log.jsonl yet.[/red]")
        raise typer.Exit(1)
    lines = log.read_text().strip().splitlines()[-last:]
    for line in lines:
        e = json.loads(line)
        style = "green" if e["verdict"] == "APPROVE" else "red"
        console.print(
            f"[dim]{e['ts']}[/dim] [{style}]{e['verdict']}[/{style}] "
            f"score={e['score']}/100 attempt={e['attempt']} tokens={e['tokens']:,} "
            f"[dim]{e.get('subject') or ''}[/dim]"
        )


@loop_app.command("deploy")
def loop_deploy(
    target: str = typer.Option(..., "--target", help="github-actions|cron|docker"),
):
    """Emit deployment config for the chosen target."""
    from .deploy import emit_deploy

    if not Path("LOOP.md").exists():
        console.print("[red]No LOOP.md here. Run inside a loop project.[/red]")
        raise typer.Exit(1)
    try:
        result = emit_deploy(target)
    except ValueError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1) from exc
    if result["path"]:
        console.print(f"[green]✓ wrote[/green] {result['path']}")
    else:
        console.print(result["content"])
