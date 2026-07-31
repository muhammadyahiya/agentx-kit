"""``agentx.azure.bootstrap`` — the identity-bootstrap primitive.

Going from "I just created a subscription" to "here's a securely-scoped,
least-privilege identity my agent (or ``azd``) can use" is, everywhere else, a
manual click-through-the-portal, copy-paste-values-into-a-``.env`` chore. This
module makes it one agent-callable call:

1. **Verify** the human already ran ``az login`` — we *never* automate login.
2. **Create** a dedicated resource group (``rg-<project>`` by default).
3. **Create** an Entra ID app registration + service principal.
4. **Assign** a least-privilege role (``Contributor`` by default) **scoped to
   that resource group** — never ``Owner``, never subscription-wide
   (:mod:`agentx.azure.guardrails` enforces this before any Azure call).
5. **Emit** either a federated (OIDC) credential for CI/CD — the passwordless,
   preferred path — or, only for local dev, a client secret with an explicit
   expiry and a printed warning.
6. **Write** a ``.env`` the agent can consume — the secret goes to the file,
   never to a log line — and, optionally, an ``azd``-shaped
   ``.azure/<env>/.env`` via :meth:`IdentityBootstrap.write_azd_env` (federated
   mode only; azd's own guidance is that its ``.env`` files must never hold
   secrets).

Everything is plan-first: :meth:`IdentityBootstrap.plan` runs the guardrails
and returns the ordered steps without touching Azure, and
:meth:`IdentityBootstrap.run` is plan-only unless called with
``execute=True``. The Azure SDK clients are lazy and injectable, so the plan /
guardrail / env-writing logic is fully testable without any ``azure-*`` extra
installed.

    from agentx.azure.bootstrap import IdentityBootstrap

    boot = IdentityBootstrap("claims-ai", subscription_id="…", github_repo="org/claims-ai")
    boot.verify_login()
    plan = boot.plan()            # dry-run, guardrail-checked, no side effects
    result = boot.run(execute=True)
    boot.write_env(result, ".env")
"""
from __future__ import annotations

import base64
import binascii
import datetime as _dt
import json
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from . import guardrails
from ._graph import GraphClient
from ._logging import azure_logger, log_operation
from .config import AzureSettings, get_azure_settings

CredentialMode = Literal["federated", "secret"]

GITHUB_OIDC_ISSUER = "https://token.actions.githubusercontent.com"
_DEFAULT_SECRET_LIFETIME_DAYS = 90

_logger = azure_logger("bootstrap")


class BootstrapError(RuntimeError):
    """Raised for bootstrap failures that aren't guardrail refusals."""


# --------------------------------------------------------------------------- #
# Value objects
# --------------------------------------------------------------------------- #
@dataclass
class LoginInfo:
    """Result of :meth:`IdentityBootstrap.verify_login`."""

    tenant_id: str | None
    subscription_id: str | None
    upn: str | None = None

    @property
    def logged_in(self) -> bool:
        return self.tenant_id is not None


@dataclass
class BootstrapStep:
    """One ordered step in a :class:`BootstrapPlan` (kind + human detail)."""

    kind: str
    detail: str


@dataclass
class BootstrapPlan:
    """The dry-run: what :meth:`IdentityBootstrap.run` *would* do, guardrail-checked."""

    project: str
    subscription_id: str
    location: str
    resource_group: str
    scope: str
    role: str
    role_id: str
    credential_mode: CredentialMode
    app_display_name: str
    steps: list[BootstrapStep] = field(default_factory=list)
    github_subject: str | None = None


@dataclass
class BootstrapResult:
    """The outcome of a bootstrap — plan plus whatever was actually created.

    ``client_secret`` is deliberately excluded from ``repr``: it is write-once
    and must reach the ``.env`` file without ever landing in a log line.
    """

    plan: BootstrapPlan
    executed: bool
    tenant_id: str | None = None
    app_id: str | None = None
    app_object_id: str | None = None
    sp_object_id: str | None = None
    role_assignment_id: str | None = None
    federated_credential_name: str | None = None
    client_secret: str | None = field(default=None, repr=False)
    secret_expiry: str | None = None

    def env(self) -> dict[str, str]:
        """The ``.env`` key/values for this identity (secret included if present)."""
        p = self.plan
        out: dict[str, str] = {
            "AZURE_TENANT_ID": self.tenant_id or "",
            "AZURE_CLIENT_ID": self.app_id or "",
            "AZURE_SUBSCRIPTION_ID": p.subscription_id,
            "AZURE_RESOURCE_GROUP": p.resource_group,
            "AZURE_LOCATION": p.location,
        }
        if p.credential_mode == "secret":
            out["AZURE_CLIENT_SECRET"] = self.client_secret or ""
        return out


# --------------------------------------------------------------------------- #
# Orchestrator
# --------------------------------------------------------------------------- #
class IdentityBootstrap:
    """Bootstrap a least-privilege Azure identity for a project.

    Args:
        project_name: Short slug; drives ``rg-<project>`` and the app display name.
        subscription_id: Target subscription (falls back to ``AZURE_SUBSCRIPTION_ID``).
        location: Azure region for the resource group.
        role: Friendly role name or GUID (default ``"Contributor"``). Refused if
            it is ``Owner`` / ``User Access Administrator`` (see guardrails).
        credential_mode: ``"federated"`` (OIDC, preferred, for CI/CD) or
            ``"secret"`` (client secret, local dev only).
        github_repo: ``owner/repo`` — required for ``federated`` mode, forms the
            OIDC subject (see ``github_entity``).
        github_entity: What the OIDC token is scoped to — ``"branch"`` (default),
            ``"tag"``, ``"pull_request"``, or ``"environment"``. Determines the
            subject shape GitHub Actions presents.
        github_branch: Branch/tag name for ``branch``/``tag`` entities (default ``"main"``).
        github_environment: Environment name — required when ``github_entity`` is
            ``"environment"``.
        github_subject: Full OIDC subject override. When set it is used verbatim,
            bypassing ``github_entity`` (for non-GitHub issuers or unusual claims).
        resource_group: Override the default ``rg-<project>`` name.
        credential / resource_client / auth_client / graph: Injectable
            dependencies — left ``None`` they are lazily constructed from the
            azure SDKs (requires ``agentx-kit[azure-bootstrap]``).
    """

    def __init__(
        self,
        project_name: str,
        *,
        subscription_id: str | None = None,
        location: str | None = None,
        role: str = "Contributor",
        credential_mode: CredentialMode = "federated",
        github_repo: str | None = None,
        github_entity: str = "branch",
        github_branch: str = "main",
        github_environment: str | None = None,
        github_subject: str | None = None,
        resource_group: str | None = None,
        settings: AzureSettings | None = None,
        credential: Any = None,
        resource_client: Any = None,
        auth_client: Any = None,
        graph: GraphClient | None = None,
    ) -> None:
        self.project = project_name
        self._settings = settings or get_azure_settings()
        self.subscription_id = subscription_id or self._settings.subscription_id or ""
        self.location = location or self._settings.location
        self.role = role
        self.credential_mode = credential_mode
        self.github_repo = github_repo
        self.github_entity = github_entity
        self.github_branch = github_branch
        self.github_environment = github_environment
        self.github_subject = github_subject
        self.resource_group = resource_group or f"rg-{project_name}"

        self._credential = credential
        self._resource_client = resource_client
        self._auth_client = auth_client
        self._graph = graph

    # ---- lazy dependencies -------------------------------------------

    def _default_credential(self) -> Any:
        """An ``AzureCliCredential`` — assumes the human already ran ``az login``.

        We use the CLI credential specifically (not the broader
        ``DefaultAzureCredential``): bootstrap is an interactive, human-in-the-
        loop operation, and login itself must never be automated.
        """
        if self._credential is not None:
            return self._credential
        try:
            from azure.identity import AzureCliCredential
        except ImportError as exc:  # pragma: no cover - exercised via importorskip
            raise BootstrapError(
                "azure-identity is not installed. Run "
                "`pip install 'agentx-kit[azure-bootstrap]'` to use the bootstrap."
            ) from exc
        self._credential = AzureCliCredential()
        return self._credential

    def _require_subscription(self) -> str:
        if not self.subscription_id:
            raise BootstrapError(
                "No subscription id. Pass subscription_id=... or set "
                "AZURE_SUBSCRIPTION_ID (e.g. from `az account show`)."
            )
        return self.subscription_id

    def _resource_mgmt(self) -> Any:
        if self._resource_client is not None:
            return self._resource_client
        try:
            from azure.mgmt.resource import ResourceManagementClient
        except ImportError as exc:  # pragma: no cover
            raise BootstrapError(
                "azure-mgmt-resource is not installed. Run "
                "`pip install 'agentx-kit[azure-bootstrap]'`."
            ) from exc
        self._resource_client = ResourceManagementClient(
            self._default_credential(), self._require_subscription()
        )
        return self._resource_client

    def _authorization(self) -> Any:
        if self._auth_client is not None:
            return self._auth_client
        try:
            from azure.mgmt.authorization import AuthorizationManagementClient
        except ImportError as exc:  # pragma: no cover
            raise BootstrapError(
                "azure-mgmt-authorization is not installed. Run "
                "`pip install 'agentx-kit[azure-bootstrap]'`."
            ) from exc
        self._auth_client = AuthorizationManagementClient(
            self._default_credential(), self._require_subscription()
        )
        return self._auth_client

    def _graph_client(self) -> GraphClient:
        if self._graph is None:
            self._graph = GraphClient(self._default_credential())
        return self._graph

    # ---- login -------------------------------------------------------

    @log_operation("bootstrap")
    def verify_login(self) -> LoginInfo:
        """Confirm the human is authenticated; return tenant / subscription info.

        Requests a management-plane token from the credential (which, for
        ``AzureCliCredential``, fails loudly if ``az login`` hasn't run) and
        reads the tenant id straight out of the token's own claims — no extra
        Graph/ARM round-trip. Login is *verified*, never performed.
        """
        cred = self._default_credential()
        try:
            token = cred.get_token("https://management.azure.com/.default").token
        except Exception as exc:  # noqa: BLE001 - surfaced as a clean message
            raise BootstrapError(
                "Not logged in to Azure. Run `az login` first — the bootstrap "
                "verifies an interactive login but never automates it."
            ) from exc
        claims = _decode_jwt_claims(token)
        return LoginInfo(
            tenant_id=claims.get("tid"),
            subscription_id=self.subscription_id or None,
            upn=claims.get("upn") or claims.get("unique_name") or claims.get("appid"),
        )

    # ---- plan (pure, guardrail-checked) ------------------------------

    def _github_subject(self) -> str | None:
        if self.credential_mode != "federated":
            return None
        if self.github_subject:
            return self.github_subject
        if not self.github_repo:
            raise BootstrapError(
                "federated mode needs github_repo='owner/repo' to form the OIDC "
                "subject (or pass github_subject=... verbatim). Or use "
                "credential_mode='secret' for local dev."
            )
        repo = self.github_repo
        entity = self.github_entity
        if entity == "environment":
            if not self.github_environment:
                raise BootstrapError(
                    "github_entity='environment' needs github_environment='<name>'."
                )
            return f"repo:{repo}:environment:{self.github_environment}"
        if entity == "pull_request":
            return f"repo:{repo}:pull_request"
        if entity == "tag":
            return f"repo:{repo}:ref:refs/tags/{self.github_branch}"
        if entity == "branch":
            return f"repo:{repo}:ref:refs/heads/{self.github_branch}"
        raise BootstrapError(
            f"unknown github_entity {entity!r}: use branch, tag, pull_request, or environment."
        )

    def plan(self) -> BootstrapPlan:
        """Return the ordered steps :meth:`run` would take — no Azure calls.

        Runs the guardrails first, so an over-privileged ``role``/scope is
        refused here, before anything is provisioned.
        """
        subscription_id = self._require_subscription()
        scope = f"/subscriptions/{subscription_id}/resourceGroups/{self.resource_group}"
        guardrails.assert_safe(self.role, scope)
        role_id = guardrails.resolve_role_id(self.role, subscription_id)
        app_name = f"{self.project}-agent"
        subject = self._github_subject()

        steps = [
            BootstrapStep("resource-group", f"create/ensure {self.resource_group} in {self.location}"),
            BootstrapStep("app-registration", f"create Entra ID app '{app_name}'"),
            BootstrapStep("service-principal", "create service principal for the app"),
            BootstrapStep("role-assignment", f"assign '{self.role}' scoped to {self.resource_group}"),
        ]
        if self.credential_mode == "federated":
            steps.append(BootstrapStep("federated-credential", f"OIDC trust for {subject}"))
        else:
            steps.append(
                BootstrapStep(
                    "client-secret",
                    f"generate client secret (expires ~{_DEFAULT_SECRET_LIFETIME_DAYS}d) — local dev only",
                )
            )
        steps.append(BootstrapStep("write-env", "emit .env for the agent / azd"))

        return BootstrapPlan(
            project=self.project,
            subscription_id=subscription_id,
            location=self.location,
            resource_group=self.resource_group,
            scope=scope,
            role=self.role,
            role_id=role_id,
            credential_mode=self.credential_mode,
            app_display_name=app_name,
            steps=steps,
            github_subject=subject,
        )

    # ---- run ---------------------------------------------------------

    @log_operation("bootstrap")
    def run(self, execute: bool = False) -> BootstrapResult:
        """Execute the bootstrap. Plan-only unless ``execute=True``.

        Returns a :class:`BootstrapResult`; when ``execute`` is ``False`` the
        result carries just the (guardrail-checked) plan and no created ids.
        """
        plan = self.plan()
        if not execute:
            return BootstrapResult(plan=plan, executed=False)

        login = self.verify_login()
        graph = self._graph_client()

        # 1. resource group
        self._resource_mgmt().resource_groups.create_or_update(
            self.resource_group, {"location": self.location}
        )

        # 2. app registration + 3. service principal
        app = graph.create_application(plan.app_display_name)
        app_object_id = app["id"]
        app_id = app["appId"]
        sp = graph.create_service_principal(app_id)
        sp_object_id = sp["id"]

        result = BootstrapResult(
            plan=plan,
            executed=True,
            tenant_id=login.tenant_id,
            app_id=app_id,
            app_object_id=app_object_id,
            sp_object_id=sp_object_id,
        )

        # 4. role assignment scoped to the resource group
        result.role_assignment_id = self._assign_role(plan, sp_object_id)

        # 5. credential: federated (preferred) or client secret (local dev)
        if plan.credential_mode == "federated":
            cred = graph.add_federated_credential(
                app_object_id,
                name=f"{self.project}-github",
                subject=plan.github_subject or "",
                issuer=GITHUB_OIDC_ISSUER,
                description=f"OIDC federation for {self.github_repo}",
            )
            result.federated_credential_name = cred.get("name", f"{self.project}-github")
        else:
            pwd = graph.add_password(app_object_id, display_name=f"{self.project}-local-dev")
            result.client_secret = pwd.get("secretText")
            result.secret_expiry = pwd.get("endDateTime") or _default_expiry_iso()
            _logger.warning(
                "Generated a client SECRET for '%s' (local dev). It is in the emitted "
                ".env only — rotate before %s and prefer federated (OIDC) for CI/CD.",
                plan.app_display_name,
                result.secret_expiry,
            )

        return result

    def _assign_role(self, plan: BootstrapPlan, principal_object_id: str) -> str:
        """Create the RG-scoped role assignment, retrying while the SP replicates.

        A freshly created service principal can lag a few seconds before it's
        visible to the RBAC plane, surfacing as a transient
        ``PrincipalNotFound``. Retry a handful of times with a short backoff.
        """
        auth = self._authorization()
        assignment_name = str(uuid.uuid4())
        params = {
            "properties": {
                "role_definition_id": plan.role_id,
                "principal_id": principal_object_id,
                "principal_type": "ServicePrincipal",
            }
        }
        last_exc: Exception | None = None
        for attempt in range(6):
            try:
                created = auth.role_assignments.create(plan.scope, assignment_name, params)
                return getattr(created, "id", assignment_name)
            except Exception as exc:  # noqa: BLE001 - retried, then re-raised
                if "PrincipalNotFound" not in str(exc):
                    raise
                last_exc = exc
                time.sleep(min(2**attempt, 8))
        raise BootstrapError(
            "Role assignment kept failing with PrincipalNotFound — the service "
            "principal never became visible to RBAC."
        ) from last_exc

    # ---- env emission ------------------------------------------------

    def write_env(self, result: BootstrapResult, path: str | Path, *, overwrite: bool = False) -> Path:
        """Write ``result.env()`` to ``path`` as ``KEY=value`` lines.

        Refuses to clobber an existing file unless ``overwrite=True`` (an
        errant re-run should not silently trash a working ``.env``). The secret,
        if any, is written to the file but never logged.
        """
        target = Path(path)
        if target.exists() and not overwrite:
            raise BootstrapError(f"{target} already exists — pass overwrite=True to replace it.")
        header = _env_header(result)
        lines = [f"{k}={v}" for k, v in result.env().items()]
        target.write_text(header + "\n".join(lines) + "\n")
        _logger.info("Wrote identity env to %s (%d keys)", target, len(result.env()))
        return target

    def write_azd_env(
        self,
        result: BootstrapResult,
        env_name: str | None = None,
        *,
        project_root: str | Path = ".",
        overwrite: bool = False,
        set_default: bool = True,
    ) -> Path:
        """Write an ``azd``-shaped environment: ``.azure/<env_name>/.env``.

        Matches the layout ``azd env new`` itself creates
        (``.azure/<env>/.env`` + a top-level ``.azure/config.json`` tracking
        ``defaultEnvironment``), so ``azd provision`` / ``azd up`` picks this
        environment up without re-prompting for subscription/location, and a
        CI job can authenticate as this identity non-interactively::

            azd auth login --client-id $AZURE_CLIENT_ID \\
                --federated-credential-provider github --tenant-id $AZURE_TENANT_ID

        Refuses ``credential_mode="secret"`` results outright: azd's own
        guidance is that its ``.env`` files are plain text and must never hold
        secrets (they're routinely shared, copied, or committed by accident).
        Use ``credential_mode="federated"`` for anything azd will read, or
        keep a secret-mode identity to a plain :meth:`write_env` file that
        stays out of ``.azure/``.

        Only the *specific* keys azd/CI need are written — never
        ``AZURE_CLIENT_SECRET``. ``defaultEnvironment`` in the top-level
        ``config.json`` is set only if that file doesn't already name one, so
        this never silently switches an existing multi-environment project's
        default.
        """
        if result.plan.credential_mode == "secret":
            raise BootstrapError(
                "Refusing to write an azd environment for a client-secret identity: "
                "azd's own .env files are plain text and must never hold secrets. "
                "Re-run bootstrap with credential_mode='federated', or use "
                "write_env() for a plain (non-azd) .env instead."
            )

        env_name = env_name or self.project
        root = Path(project_root)
        env_dir = root / ".azure" / env_name
        env_file = env_dir / ".env"
        if env_file.exists() and not overwrite:
            raise BootstrapError(f"{env_file} already exists — pass overwrite=True to replace it.")

        env_dir.mkdir(parents=True, exist_ok=True)
        p = result.plan
        values = {
            "AZURE_ENV_NAME": env_name,
            "AZURE_LOCATION": p.location,
            "AZURE_SUBSCRIPTION_ID": p.subscription_id,
            "AZURE_RESOURCE_GROUP": p.resource_group,
            "AZURE_TENANT_ID": result.tenant_id or "",
            "AZURE_CLIENT_ID": result.app_id or "",
        }
        env_file.write_text("\n".join(f"{k}={v}" for k, v in values.items()) + "\n")

        if set_default:
            config_path = root / ".azure" / "config.json"
            config: dict[str, Any] = {}
            if config_path.exists():
                try:
                    config = json.loads(config_path.read_text())
                except json.JSONDecodeError:
                    config = {}
            if "defaultEnvironment" not in config:
                config["defaultEnvironment"] = env_name
                config_path.write_text(json.dumps(config, indent=2) + "\n")

        _logger.info("Wrote azd environment '%s' to %s", env_name, env_dir)
        return env_dir


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _decode_jwt_claims(token: str) -> dict[str, Any]:
    """Read (not verify) the claims of a JWT we were just handed by our own credential."""
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)  # restore base64url padding
        return json.loads(base64.urlsafe_b64decode(payload))
    except (IndexError, ValueError, binascii.Error, json.JSONDecodeError):
        return {}


def _default_expiry_iso() -> str:
    when = _dt.datetime.now(_dt.timezone.utc) + _dt.timedelta(days=_DEFAULT_SECRET_LIFETIME_DAYS)
    return when.replace(microsecond=0).isoformat()


def _env_header(result: BootstrapResult) -> str:
    p = result.plan
    if p.credential_mode == "federated":
        note = (
            "# Passwordless (OIDC) identity — no secret here. Your CI presents a\n"
            "# federated token; DefaultAzureCredential picks up TENANT/CLIENT/SUBSCRIPTION.\n"
        )
    else:
        note = (
            "# LOCAL DEV identity with a client SECRET below. Do NOT commit this file.\n"
            f"# Rotate the secret before {result.secret_expiry or 'its expiry'} and prefer\n"
            "# federated (OIDC) credentials for CI/CD.\n"
        )
    return (
        f"# Generated by `agentx azure bootstrap` for project '{p.project}'.\n"
        f"# Identity scoped to resource group '{p.resource_group}' with role '{p.role}'.\n"
        f"{note}"
    )
