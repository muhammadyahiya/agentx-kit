"""Unit tests for the `agentx azure` CLI (typer.testing.CliRunner)."""
from __future__ import annotations

from unittest import mock

from typer.testing import CliRunner

from agentx.azure.cli import azure_app

runner = CliRunner()


def test_init_writes_pipeline_yaml_and_env_example(tmp_path):
    result = runner.invoke(azure_app, ["init", "--name", "claims-ai", "--output", str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert (tmp_path / "pipeline.yaml").exists()
    assert (tmp_path / ".env.example").exists()
    assert "claims-ai" in (tmp_path / "pipeline.yaml").read_text()
    assert "AZURE_STORAGE_CONNECTION_STRING" in (tmp_path / ".env.example").read_text()


def test_create_unknown_template_errors():
    result = runner.invoke(azure_app, ["create", "not-a-template"])
    assert result.exit_code != 0


def test_create_writes_starter_file(tmp_path):
    target = tmp_path / "worker.py"
    result = runner.invoke(azure_app, ["create", "aiops", "--name", "claims-ai", "--output", str(target)])
    assert result.exit_code == 0, result.output
    content = target.read_text()
    assert "AIOpsPipeline" in content
    assert "agentx.azure.templates" in content


def test_plan_prints_steps(tmp_path):
    yaml_path = tmp_path / "pipeline.yaml"
    yaml_path.write_text("pipeline:\n  name: claims-ai\nstorage:\n  blob: claims\n")
    result = runner.invoke(azure_app, ["plan", str(yaml_path)])
    assert result.exit_code == 0, result.output
    assert "blob_storage" in result.output
    assert "claims" in result.output


def test_deploy_defaults_to_plan_only(tmp_path):
    yaml_path = tmp_path / "pipeline.yaml"
    yaml_path.write_text("pipeline:\n  name: claims-ai\nstorage:\n  blob: claims\n")
    result = runner.invoke(azure_app, ["deploy", str(yaml_path)])
    assert result.exit_code == 0, result.output
    assert "planned" in result.output


def test_deploy_execute_wires_steps(tmp_path, monkeypatch):
    import agentx.azure.pipeline as pipeline_mod

    called = []
    monkeypatch.setitem(pipeline_mod._WIRERS, "blob_storage", lambda config: called.append(config) or "wired")

    yaml_path = tmp_path / "pipeline.yaml"
    yaml_path.write_text("pipeline:\n  name: claims-ai\nstorage:\n  blob: claims\n")
    result = runner.invoke(azure_app, ["deploy", str(yaml_path), "--execute"])

    assert result.exit_code == 0, result.output
    assert "executed" in result.output
    assert called == [{"container": "claims"}]


def test_destroy_without_yes_aborts_on_no():
    result = runner.invoke(azure_app, ["destroy", "processor"], input="n\n")
    assert result.exit_code != 0


def test_destroy_with_yes_calls_remove(monkeypatch):
    mock_remove = mock.Mock()
    monkeypatch.setattr("agentx.azure.containerapp.ContainerAppService.remove", mock_remove)
    result = runner.invoke(azure_app, ["destroy", "processor", "--yes", "--resource-group", "rg-1"])
    assert result.exit_code == 0, result.output
    mock_remove.assert_called_once_with("processor")


# ---- bootstrap ----------------------------------------------------------- #
SUB = "11111111-1111-1111-1111-111111111111"


def test_bootstrap_plan_only_lists_steps():
    result = runner.invoke(
        azure_app,
        ["bootstrap", "claims-ai", "-s", SUB, "--github-repo", "org/claims-ai"],
    )
    assert result.exit_code == 0, result.output
    assert "federated-credential" in result.output
    assert "Plan only" in result.output
    assert "rg-claims-ai" in result.output


def test_bootstrap_refuses_owner_role():
    result = runner.invoke(
        azure_app,
        ["bootstrap", "x", "-s", SUB, "--role", "Owner", "--github-repo", "o/r"],
    )
    assert result.exit_code == 1
    assert "Refusing" in result.output


def test_bootstrap_federated_requires_repo():
    result = runner.invoke(azure_app, ["bootstrap", "x", "-s", SUB])
    assert result.exit_code == 1
    assert "github_repo" in result.output


def test_bootstrap_bad_mode_rejected():
    result = runner.invoke(azure_app, ["bootstrap", "x", "-s", SUB, "--mode", "nope"])
    assert result.exit_code == 1


def test_bootstrap_plan_writes_viz(tmp_path):
    out = tmp_path / "dag.html"
    result = runner.invoke(
        azure_app,
        ["bootstrap", "claims-ai", "-s", SUB, "--github-repo", "o/r", "--viz", str(out)],
    )
    assert result.exit_code == 0, result.output
    assert out.exists()


def test_bootstrap_execute_runs_and_writes_env(tmp_path, monkeypatch):
    """--execute path with the orchestrator's run/write_env stubbed."""
    from agentx.azure import bootstrap as boot_mod

    env_path = tmp_path / ".env"

    class FakePlan:
        credential_mode = "federated"

    class FakeResult:
        app_id = "client-123"
        role_assignment_id = "/ra/1"
        plan = FakePlan()

    monkeypatch.setattr(boot_mod.IdentityBootstrap, "run", lambda self, execute=False: FakeResult())
    monkeypatch.setattr(
        boot_mod.IdentityBootstrap,
        "write_env",
        lambda self, result, path, overwrite=False: env_path,
    )

    result = runner.invoke(
        azure_app,
        ["bootstrap", "claims-ai", "-s", SUB, "--github-repo", "o/r",
         "--execute", "--env-out", str(env_path)],
    )
    assert result.exit_code == 0, result.output
    assert "Provisioned" in result.output
    assert "client-123" in result.output


def test_bootstrap_execute_with_azd_env(tmp_path, monkeypatch):
    """--azd-env writes a real .azure/<name>/.env under --project-root."""
    from agentx.azure import bootstrap as boot_mod

    env_path = tmp_path / ".env"

    class FakePlan:
        credential_mode = "federated"
        location = "eastus"
        subscription_id = SUB
        resource_group = "rg-claims-ai"

    class FakeResult:
        app_id = "client-123"
        role_assignment_id = "/ra/1"
        tenant_id = "tenant-9"
        plan = FakePlan()

    monkeypatch.setattr(boot_mod.IdentityBootstrap, "run", lambda self, execute=False: FakeResult())
    monkeypatch.setattr(
        boot_mod.IdentityBootstrap,
        "write_env",
        lambda self, result, path, overwrite=False: env_path,
    )

    result = runner.invoke(
        azure_app,
        ["bootstrap", "claims-ai", "-s", SUB, "--github-repo", "o/r",
         "--execute", "--env-out", str(env_path),
         "--azd-env", "dev", "--project-root", str(tmp_path)],
    )
    assert result.exit_code == 0, result.output
    assert "azd environment" in result.output
    assert "federated-credential-provider github" in result.output

    azd_env_file = tmp_path / ".azure" / "dev" / ".env"
    assert azd_env_file.exists()
    text = azd_env_file.read_text()
    assert "AZURE_ENV_NAME=dev" in text
    assert "AZURE_CLIENT_ID=client-123" in text
    assert "SECRET" not in text


def test_whoami_reports_login(monkeypatch):
    from agentx.azure import bootstrap as boot_mod

    monkeypatch.setattr(
        boot_mod.IdentityBootstrap,
        "verify_login",
        lambda self: boot_mod.LoginInfo(tenant_id="t-1", subscription_id=None, upn="dev@x.com"),
    )
    result = runner.invoke(azure_app, ["whoami"])
    assert result.exit_code == 0, result.output
    assert "t-1" in result.output
    assert "dev@x.com" in result.output
