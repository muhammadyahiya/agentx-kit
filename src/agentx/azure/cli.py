"""``agentx azure`` — scaffold, plan, and deploy Azure AI pipelines from the CLI.

    agentx azure init                 # write pipeline.yaml + .env.example
    agentx azure create aiops         # write a starter <name>_pipeline.py
    agentx azure plan pipeline.yaml   # print the steps a config would wire
    agentx azure deploy pipeline.yaml # deploy (--execute for real; plan-only by default)
    agentx azure destroy <name>       # tear down a deployed Container App (confirms first)

    agentx azure whoami               # verify `az login` and show tenant/subscription
    agentx azure bootstrap <project>  # least-privilege identity (plan-only; --execute for real)
"""
from __future__ import annotations

from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

azure_app = typer.Typer(help="Scaffold, plan, and deploy Azure AI pipelines.", no_args_is_help=True)
console = Console()

_TEMPLATES = {
    "aiops": ("AIOpsPipeline", "agentx.azure.templates", 'AIOpsPipeline(name="{name}", storage="{name}-storage", queue="{name}-queue")'),
    "mlops": ("MLOpsPipeline", "agentx.azure.templates", 'MLOpsPipeline(dataset="dataset.csv", experiment="{name}")'),
    "rag": ("RAGPipeline", "agentx.azure.templates", 'RAGPipeline(documents="docs/")'),
    "chatbot": ("ChatbotPipeline", "agentx.azure.templates", 'ChatbotPipeline(name="{name}")'),
    "document-ai": ("DocumentAIPipeline", "agentx.azure.templates", 'DocumentAIPipeline(name="{name}", storage="{name}-storage", queue="{name}-queue")'),
}

_ENV_EXAMPLE = """\
# Managed Identity is preferred — leave the rest blank in production and let
# DefaultAzureCredential authenticate via the deployed identity. Fill in a
# connection string / key per-service only for local dev.
AZURE_CLIENT_ID=

AZURE_STORAGE_CONNECTION_STRING=
AZURE_SERVICEBUS_CONNECTION_STRING=
AZURE_SERVICEBUS_NAMESPACE=
AZURE_COSMOS_CONNECTION_STRING=
AZURE_COSMOS_ENDPOINT=
AZURE_COSMOS_KEY=
AZURE_KEYVAULT_URL=
AZURE_EVENTGRID_TOPIC_ENDPOINT=
AZURE_EVENTGRID_TOPIC_KEY=
APPLICATIONINSIGHTS_CONNECTION_STRING=

AZURE_SUBSCRIPTION_ID=
AZURE_RESOURCE_GROUP=
AZURE_LOCATION=eastus
AZURE_ML_WORKSPACE_NAME=
"""

_PIPELINE_YAML_TEMPLATE = """\
pipeline:
  name: {name}
storage:
  blob: {name}-storage
queue:
  servicebus: {name}-queue
worker:
  replicas: 1
database:
  cosmos: {name}db
monitoring:
  appinsights: true
"""


@azure_app.command()
def init(
    name: str = typer.Option("my-pipeline", "--name", help="Pipeline name used in the generated files."),
    output: Path = typer.Option(Path("."), "--output", "-o", help="Directory to write pipeline.yaml + .env.example into."),
) -> None:
    """Write a starter pipeline.yaml + .env.example."""
    output.mkdir(parents=True, exist_ok=True)
    (output / "pipeline.yaml").write_text(_PIPELINE_YAML_TEMPLATE.format(name=name))
    (output / ".env.example").write_text(_ENV_EXAMPLE)
    console.print(f"[green]Wrote[/] {output / 'pipeline.yaml'} and {output / '.env.example'}")


@azure_app.command()
def create(
    template: str = typer.Argument(..., help=f"One of: {', '.join(_TEMPLATES)}"),
    name: str = typer.Option("my-pipeline", "--name", help="Pipeline/resource name."),
    output: Path = typer.Option(None, "--output", "-o", help="File to write (default: <name>_pipeline.py)."),
) -> None:
    """Write a starter Python file wiring up the chosen template."""
    if template not in _TEMPLATES:
        console.print(f"[red]Unknown template {template!r}.[/] Choose from: {', '.join(_TEMPLATES)}")
        raise typer.Exit(1)
    class_name, module, ctor = _TEMPLATES[template]
    target = output or Path(f"{name.replace('-', '_')}_pipeline.py")
    target.write_text(
        f'"""Starter {class_name} — fill in the pieces marked TODO."""\n'
        f"from {module} import {class_name}\n\n\n"
        f"pipeline = {ctor.format(name=name)}\n\n"
        "if __name__ == \"__main__\":\n"
        "    pass  # TODO: call the methods this template exposes (see docs/azure.md)\n"
    )
    console.print(f"[green]Wrote[/] {target}")


@azure_app.command()
def plan(config: Path = typer.Argument(..., help="Path to a pipeline.yaml file.")) -> None:
    """Print the steps a pipeline config would wire, without touching Azure."""
    from .yaml_config import load_pipeline

    pipeline = load_pipeline(config)
    table = Table(title=f"Plan: {pipeline.name}")
    table.add_column("step", style="cyan")
    table.add_column("config")
    for step in pipeline.plan():
        kind = step.pop("kind")
        table.add_row(kind, str(step))
    console.print(table)


@azure_app.command()
def deploy(
    config: Path = typer.Argument(..., help="Path to a pipeline.yaml file."),
    execute: bool = typer.Option(
        False, "--execute", help="Actually wire each step (requires azure-* extras + credentials). Default: plan only."
    ),
) -> None:
    """Deploy a pipeline from a YAML config (plan-only unless --execute)."""
    from .yaml_config import load_pipeline

    pipeline = load_pipeline(config)
    pipeline.deploy(execute=execute)
    mode = "executed" if execute else "planned (pass --execute to actually wire it up)"
    console.print(f"[green]Pipeline '{pipeline.name}' {mode}.[/]")


@azure_app.command()
def destroy(
    name: str = typer.Argument(..., help="Container App name to delete."),
    resource_group: str = typer.Option(None, "--resource-group", "-g"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip the confirmation prompt."),
) -> None:
    """Delete a deployed Container App. Irreversible — confirms before acting."""
    if not yes and not typer.confirm(f"Really delete Container App '{name}'? This cannot be undone."):
        raise typer.Abort()

    from .containerapp import ContainerAppService

    ContainerAppService(image="", resource_group=resource_group).remove(name)
    console.print(f"[green]Deleted[/] Container App '{name}'.")


# --------------------------------------------------------------------------- #
# `agentx azure bootstrap …` — the identity-bootstrap primitive
# --------------------------------------------------------------------------- #
@azure_app.command()
def whoami() -> None:
    """Verify `az login` succeeded and print the tenant / signed-in identity."""
    from .bootstrap import BootstrapError, IdentityBootstrap

    try:
        info = IdentityBootstrap("whoami").verify_login()
    except BootstrapError as exc:
        console.print(f"[red]{exc}[/]")
        raise typer.Exit(1)
    console.print(f"[green]Logged in.[/] tenant [cyan]{info.tenant_id}[/] as [cyan]{info.upn}[/]")


@azure_app.command()
def bootstrap(
    project: str = typer.Argument(..., help="Project slug — drives rg-<project> and the app name."),
    subscription: str = typer.Option(None, "--subscription", "-s", help="Subscription id (else AZURE_SUBSCRIPTION_ID)."),
    location: str = typer.Option(None, "--location", "-l", help="Region for the resource group (default eastus / env)."),
    role: str = typer.Option("Contributor", "--role", help="Role to assign (RG-scoped). Owner is refused."),
    mode: str = typer.Option("federated", "--mode", help="Credential mode: 'federated' (OIDC, CI/CD) or 'secret' (local dev)."),
    github_repo: str = typer.Option(None, "--github-repo", help="owner/repo — required for federated (OIDC) mode."),
    github_entity: str = typer.Option("branch", "--github-entity", help="OIDC subject scope: branch | tag | pull_request | environment."),
    github_branch: str = typer.Option("main", "--github-branch", help="Branch/tag name for the branch/tag OIDC subject."),
    github_environment: str = typer.Option(None, "--github-environment", help="Environment name (with --github-entity environment)."),
    github_subject: str = typer.Option(None, "--github-subject", help="Full OIDC subject override (used verbatim; bypasses --github-entity)."),
    env_out: Path = typer.Option(Path(".env"), "--env-out", help="Where to write the identity .env (only with --execute)."),
    azd_env: str = typer.Option(None, "--azd-env", help="Also write .azure/<name>/.env for `azd` (federated mode only)."),
    project_root: Path = typer.Option(Path("."), "--project-root", help="Where to write .azure/ for --azd-env (default: cwd)."),
    viz: Path = typer.Option(None, "--viz", help="Also write an HTML DAG of what was provisioned (uses optimumai if installed)."),
    execute: bool = typer.Option(False, "--execute", help="Actually provision (needs `az login` + azure-bootstrap extra). Default: plan only."),
    overwrite: bool = typer.Option(False, "--overwrite", help="Overwrite an existing .env / azd environment."),
) -> None:
    """Bootstrap a least-privilege Azure identity for PROJECT (plan-only unless --execute)."""
    from .bootstrap import BootstrapError, IdentityBootstrap
    from .guardrails import RiskyOperationError

    if mode not in ("federated", "secret"):
        console.print("[red]--mode must be 'federated' or 'secret'.[/]")
        raise typer.Exit(1)

    boot = IdentityBootstrap(
        project,
        subscription_id=subscription,
        location=location,
        role=role,
        credential_mode=mode,  # type: ignore[arg-type]
        github_repo=github_repo,
        github_entity=github_entity,
        github_branch=github_branch,
        github_environment=github_environment,
        github_subject=github_subject,
    )

    try:
        plan = boot.plan()  # guardrail-checked, no Azure calls
    except (RiskyOperationError, BootstrapError) as exc:
        console.print(f"[red]{exc}[/]")
        raise typer.Exit(1)

    table = Table(title=f"Bootstrap plan: {plan.project}  →  {plan.resource_group}")
    table.add_column("step", style="cyan")
    table.add_column("detail")
    for step in plan.steps:
        table.add_row(step.kind, step.detail)
    console.print(table)
    console.print(f"[dim]scope:[/] {plan.scope}")

    if not execute:
        console.print("[yellow]Plan only.[/] Re-run with [bold]--execute[/] to provision (requires `az login`).")
        if viz:
            from ._viz import render

            render(plan, "html", viz)
            console.print(f"[green]Wrote[/] provisioning DAG preview to {viz}")
        return

    try:
        result = boot.run(execute=True)
        target = boot.write_env(result, env_out, overwrite=overwrite)
    except (RiskyOperationError, BootstrapError) as exc:
        console.print(f"[red]{exc}[/]")
        raise typer.Exit(1)

    console.print(f"[green]Provisioned.[/] client id [cyan]{result.app_id}[/], role assignment [cyan]{result.role_assignment_id}[/]")
    console.print(f"[green]Wrote[/] identity env to {target}")
    if plan.credential_mode == "secret":
        console.print("[yellow]A client secret is in that .env — do not commit it; rotate before expiry.[/]")

    if azd_env:
        try:
            azd_dir = boot.write_azd_env(result, azd_env, project_root=project_root, overwrite=overwrite)
        except BootstrapError as exc:
            console.print(f"[red]{exc}[/]")
            raise typer.Exit(1)
        console.print(f"[green]Wrote[/] azd environment to {azd_dir}")
        console.print(
            "[dim]CI auth:[/] azd auth login --client-id $AZURE_CLIENT_ID "
            "--federated-credential-provider github --tenant-id $AZURE_TENANT_ID"
        )

    if viz:
        from ._viz import render

        render(result, "html", viz)
        console.print(f"[green]Wrote[/] provisioning DAG to {viz}")


@azure_app.command("bootstrap-destroy")
def bootstrap_destroy(
    project: str = typer.Argument(..., help="Project slug used at bootstrap time."),
    subscription: str = typer.Option(None, "--subscription", "-s"),
    app_object_id: str = typer.Option(None, "--app-object-id", help="App registration object id to delete."),
    delete_resource_group: bool = typer.Option(False, "--delete-rg", help="Also delete rg-<project> and everything in it."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip the confirmation prompt."),
) -> None:
    """Tear down a bootstrapped identity (app registration, optionally the resource group)."""
    from .bootstrap import BootstrapError, IdentityBootstrap

    rg = f"rg-{project}"
    what = f"app registration {app_object_id or '(pass --app-object-id)'}"
    if delete_resource_group:
        what += f" and resource group '{rg}' (and everything in it)"
    if not yes and not typer.confirm(f"Really delete {what}? This cannot be undone."):
        raise typer.Abort()

    boot = IdentityBootstrap(project, subscription_id=subscription)
    try:
        if app_object_id:
            boot._graph_client().delete_application(app_object_id)
            console.print(f"[green]Deleted[/] app registration {app_object_id}")
        if delete_resource_group:
            boot._resource_mgmt().resource_groups.begin_delete(rg)
            console.print(f"[green]Deleting[/] resource group {rg} (async)")
    except BootstrapError as exc:
        console.print(f"[red]{exc}[/]")
        raise typer.Exit(1)
