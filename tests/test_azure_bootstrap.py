"""Unit tests for agentx.azure.bootstrap.IdentityBootstrap.

The Azure SDK clients and Microsoft Graph client are injected as fakes, so the
whole orchestration — plan, guardrails, run, env emission — is exercised
without any live Azure or any ``azure-*`` extra installed.
"""
from __future__ import annotations

import base64
import json

import pytest

from agentx.azure import guardrails
from agentx.azure.bootstrap import BootstrapError, IdentityBootstrap

SUB = "11111111-1111-1111-1111-111111111111"


# --------------------------------------------------------------------------- #
# fakes
# --------------------------------------------------------------------------- #
def _jwt(claims: dict) -> str:
    payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode()
    return f"header.{payload}.sig"


class FakeToken:
    def __init__(self, token: str) -> None:
        self.token = token


class FakeCredential:
    def __init__(self, claims: dict | None = None, fail: bool = False) -> None:
        self._claims = claims or {"tid": "tenant-9", "upn": "dev@example.com"}
        self._fail = fail

    def get_token(self, *_scopes: str) -> FakeToken:
        if self._fail:
            raise RuntimeError("please run `az login`")
        return FakeToken(_jwt(self._claims))


class FakeGraph:
    """Records calls; returns plausible Graph payloads."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def create_application(self, display_name):
        self.calls.append("create_application")
        return {"id": "app-obj-1", "appId": "client-123", "displayName": display_name}

    def create_service_principal(self, app_id):
        self.calls.append("create_service_principal")
        return {"id": "sp-obj-1", "appId": app_id}

    def add_federated_credential(self, app_object_id, **kw):
        self.calls.append("add_federated_credential")
        return {"name": kw["name"], "subject": kw["subject"]}

    def add_password(self, app_object_id, **kw):
        self.calls.append("add_password")
        return {"secretText": "S3CR3T", "endDateTime": "2026-11-01T00:00:00+00:00"}

    def delete_application(self, app_object_id):
        self.calls.append("delete_application")


class FakeResourceGroups:
    def __init__(self) -> None:
        self.created: list[tuple[str, dict]] = []

    def create_or_update(self, name, params):
        self.created.append((name, params))
        return {"id": f"/subscriptions/{SUB}/resourceGroups/{name}"}


class FakeResourceClient:
    def __init__(self) -> None:
        self.resource_groups = FakeResourceGroups()


class FakeRoleAssignments:
    def __init__(self, fail_times: int = 0) -> None:
        self.fail_times = fail_times
        self.calls: list[tuple] = []

    def create(self, scope, name, params):
        self.calls.append((scope, name, params))
        if len(self.calls) <= self.fail_times:
            raise RuntimeError("PrincipalNotFound: principal not replicated yet")
        return type("RA", (), {"id": f"{scope}/providers/Microsoft.Authorization/roleAssignments/{name}"})()


class FakeAuthClient:
    def __init__(self, fail_times: int = 0) -> None:
        self.role_assignments = FakeRoleAssignments(fail_times)


def make_boot(**kwargs):
    defaults = dict(
        subscription_id=SUB,
        github_repo="org/demo",
        credential=FakeCredential(),
        resource_client=FakeResourceClient(),
        auth_client=FakeAuthClient(),
        graph=FakeGraph(),
    )
    defaults.update(kwargs)
    return IdentityBootstrap(kwargs.pop("project", "demo"), **defaults)


# --------------------------------------------------------------------------- #
# verify_login
# --------------------------------------------------------------------------- #
def test_verify_login_reads_tenant_from_token():
    boot = make_boot(credential=FakeCredential({"tid": "abc", "upn": "me@x.com"}))
    info = boot.verify_login()
    assert info.logged_in
    assert info.tenant_id == "abc"
    assert info.upn == "me@x.com"


def test_verify_login_raises_when_not_logged_in():
    boot = make_boot(credential=FakeCredential(fail=True))
    with pytest.raises(BootstrapError, match="az login"):
        boot.verify_login()


# --------------------------------------------------------------------------- #
# plan
# --------------------------------------------------------------------------- #
def test_plan_lists_steps_and_scope():
    plan = make_boot().plan()
    kinds = [s.kind for s in plan.steps]
    assert kinds == [
        "resource-group",
        "app-registration",
        "service-principal",
        "role-assignment",
        "federated-credential",
        "write-env",
    ]
    assert plan.scope == f"/subscriptions/{SUB}/resourceGroups/rg-demo"
    assert plan.github_subject == "repo:org/demo:ref:refs/heads/main"


@pytest.mark.parametrize(
    "kwargs, expected",
    [
        ({}, "repo:org/demo:ref:refs/heads/main"),
        ({"github_branch": "release"}, "repo:org/demo:ref:refs/heads/release"),
        ({"github_entity": "tag", "github_branch": "v1.2.3"}, "repo:org/demo:ref:refs/tags/v1.2.3"),
        ({"github_entity": "pull_request"}, "repo:org/demo:pull_request"),
        ({"github_entity": "environment", "github_environment": "prod"}, "repo:org/demo:environment:prod"),
        ({"github_subject": "repo:x/y:custom:thing"}, "repo:x/y:custom:thing"),
    ],
)
def test_github_subject_shapes(kwargs, expected):
    assert make_boot(**kwargs).plan().github_subject == expected


def test_environment_entity_requires_environment_name():
    with pytest.raises(BootstrapError, match="github_environment"):
        make_boot(github_entity="environment").plan()


def test_unknown_github_entity_rejected():
    with pytest.raises(BootstrapError, match="unknown github_entity"):
        make_boot(github_entity="weird").plan()


def test_plan_secret_mode_step():
    plan = make_boot(credential_mode="secret").plan()
    assert any(s.kind == "client-secret" for s in plan.steps)


def test_plan_refuses_owner_role():
    with pytest.raises(guardrails.RiskyOperationError):
        make_boot(role="Owner").plan()


def test_plan_federated_requires_github_repo():
    with pytest.raises(BootstrapError, match="github_repo"):
        make_boot(github_repo=None).plan()


def test_plan_requires_subscription():
    boot = IdentityBootstrap("demo", subscription_id=None, credential=FakeCredential())
    with pytest.raises(BootstrapError, match="subscription"):
        boot.plan()


# --------------------------------------------------------------------------- #
# run
# --------------------------------------------------------------------------- #
def test_run_plan_only_touches_nothing():
    graph = FakeGraph()
    rc = FakeResourceClient()
    boot = make_boot(graph=graph, resource_client=rc)
    result = boot.run(execute=False)
    assert result.executed is False
    assert graph.calls == []
    assert rc.resource_groups.created == []


def test_run_execute_federated_full_flow():
    graph = FakeGraph()
    rc = FakeResourceClient()
    ac = FakeAuthClient()
    boot = make_boot(graph=graph, resource_client=rc, auth_client=ac)
    result = boot.run(execute=True)

    assert result.executed
    assert result.app_id == "client-123"
    assert result.sp_object_id == "sp-obj-1"
    assert result.tenant_id == "tenant-9"
    assert result.federated_credential_name == "demo-github"
    assert result.client_secret is None
    # resource group created in the right place
    assert rc.resource_groups.created == [("rg-demo", {"location": "eastus"})]
    # role assignment scoped to the RG, principal = the SP, type ServicePrincipal
    scope, _name, params = ac.role_assignments.calls[0]
    assert scope == f"/subscriptions/{SUB}/resourceGroups/rg-demo"
    props = params["properties"]
    assert props["principal_id"] == "sp-obj-1"
    assert props["principal_type"] == "ServicePrincipal"
    assert props["role_definition_id"].endswith("b24988ac-6180-42a0-ab88-20f7382dd24c")
    assert graph.calls == [
        "create_application",
        "create_service_principal",
        "add_federated_credential",
    ]


def test_run_execute_secret_mode_keeps_secret_out_of_repr():
    boot = make_boot(credential_mode="secret", github_repo=None)
    result = boot.run(execute=True)
    assert result.client_secret == "S3CR3T"
    assert "S3CR3T" not in repr(result)
    assert result.env()["AZURE_CLIENT_SECRET"] == "S3CR3T"


def test_role_assignment_retries_on_principal_not_found(monkeypatch):
    monkeypatch.setattr("agentx.azure.bootstrap.time.sleep", lambda *_: None)
    ac = FakeAuthClient(fail_times=2)
    boot = make_boot(auth_client=ac)
    result = boot.run(execute=True)
    assert len(ac.role_assignments.calls) == 3  # 2 failures + 1 success
    assert result.role_assignment_id is not None


def test_role_assignment_non_principal_error_is_not_retried():
    class Boom(FakeAuthClient):
        def __init__(self):
            super().__init__()
            self.role_assignments = _AlwaysBoom()

    with pytest.raises(RuntimeError, match="nope"):
        make_boot(auth_client=Boom()).run(execute=True)


class _AlwaysBoom:
    def create(self, *a, **k):
        raise RuntimeError("nope, some other error")


# --------------------------------------------------------------------------- #
# write_env
# --------------------------------------------------------------------------- #
def test_write_env_federated_has_no_secret_key(tmp_path):
    boot = make_boot()
    result = boot.run(execute=True)
    target = boot.write_env(result, tmp_path / ".env")
    text = target.read_text()
    assert "AZURE_CLIENT_ID=client-123" in text
    assert "AZURE_CLIENT_SECRET" not in text
    assert "OIDC" in text  # header mentions the passwordless path


def test_write_env_secret_mode_warns_in_header(tmp_path):
    boot = make_boot(credential_mode="secret", github_repo=None)
    result = boot.run(execute=True)
    target = boot.write_env(result, tmp_path / ".env")
    text = target.read_text()
    assert "AZURE_CLIENT_SECRET=S3CR3T" in text
    assert "do NOT commit" in text.lower() or "do not commit" in text.lower()


def test_write_env_refuses_to_clobber(tmp_path):
    boot = make_boot()
    result = boot.run(execute=True)
    dest = tmp_path / ".env"
    dest.write_text("existing")
    with pytest.raises(BootstrapError, match="already exists"):
        boot.write_env(result, dest)
    boot.write_env(result, dest, overwrite=True)  # ok with overwrite
    assert "AZURE_CLIENT_ID" in dest.read_text()


# --------------------------------------------------------------------------- #
# write_azd_env
# --------------------------------------------------------------------------- #
def test_write_azd_env_layout_and_keys(tmp_path):
    boot = make_boot()
    result = boot.run(execute=True)
    env_dir = boot.write_azd_env(result, "dev", project_root=tmp_path)

    assert env_dir == tmp_path / ".azure" / "dev"
    env_text = (env_dir / ".env").read_text()
    assert "AZURE_ENV_NAME=dev" in env_text
    assert "AZURE_LOCATION=eastus" in env_text
    assert f"AZURE_SUBSCRIPTION_ID={SUB}" in env_text
    assert "AZURE_RESOURCE_GROUP=rg-demo" in env_text
    assert "AZURE_TENANT_ID=tenant-9" in env_text
    assert "AZURE_CLIENT_ID=client-123" in env_text
    # never a secret key, even accidentally
    assert "SECRET" not in env_text

    config = json.loads((tmp_path / ".azure" / "config.json").read_text())
    assert config["defaultEnvironment"] == "dev"


def test_write_azd_env_defaults_name_to_project(tmp_path):
    boot = make_boot()
    result = boot.run(execute=True)
    env_dir = boot.write_azd_env(result, project_root=tmp_path)
    assert env_dir == tmp_path / ".azure" / "demo"


def test_write_azd_env_refuses_secret_mode(tmp_path):
    boot = make_boot(credential_mode="secret", github_repo=None)
    result = boot.run(execute=True)
    with pytest.raises(BootstrapError, match="secret"):
        boot.write_azd_env(result, "dev", project_root=tmp_path)
    assert not (tmp_path / ".azure").exists()


def test_write_azd_env_refuses_to_clobber(tmp_path):
    boot = make_boot()
    result = boot.run(execute=True)
    boot.write_azd_env(result, "dev", project_root=tmp_path)
    with pytest.raises(BootstrapError, match="already exists"):
        boot.write_azd_env(result, "dev", project_root=tmp_path)
    boot.write_azd_env(result, "dev", project_root=tmp_path, overwrite=True)  # ok


def test_write_azd_env_preserves_existing_default(tmp_path):
    boot = make_boot()
    result = boot.run(execute=True)
    boot.write_azd_env(result, "dev", project_root=tmp_path)
    boot.write_azd_env(result, "staging", project_root=tmp_path)
    config = json.loads((tmp_path / ".azure" / "config.json").read_text())
    assert config["defaultEnvironment"] == "dev"  # untouched by the second write
    assert (tmp_path / ".azure" / "staging" / ".env").exists()


def test_write_azd_env_set_default_false_skips_config(tmp_path):
    boot = make_boot()
    result = boot.run(execute=True)
    boot.write_azd_env(result, "dev", project_root=tmp_path, set_default=False)
    assert not (tmp_path / ".azure" / "config.json").exists()
