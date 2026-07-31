"""Guardrails for ``agentx azure bootstrap`` — refuse over-privileged identities.

The whole point of the bootstrap layer is to go from "I just created a
subscription" to "a securely-scoped, least-privilege identity my agent can
use" *without* the usual copy-paste-Owner-into-a-.env footgun. So the rules
that keep it least-privilege live here, in one place, as pure functions that
touch no network:

* **Scope must be a resource group.** Never a whole subscription, never a
  management group — an agent that can delete every resource in the
  subscription is exactly what we're trying not to hand out.
* **Role must be write-scoped, never an ownership/RBAC-granting role.**
  ``Owner`` and ``User Access Administrator`` both let the principal grant
  *itself* more access, which defeats the scoping above. ``Contributor`` (the
  default) can manage resources but not hand out roles.

Both checks raise :class:`RiskyOperationError` — the bootstrap orchestrator
runs them before it ever calls Azure, so ``plan()`` surfaces the refusal
without provisioning anything.
"""
from __future__ import annotations

import re

# ---- built-in role definition GUIDs (stable across every tenant) ----
# https://learn.microsoft.com/azure/role-based-access-control/built-in-roles
ROLE_IDS: dict[str, str] = {
    "Contributor": "b24988ac-6180-42a0-ab88-20f7382dd24c",
    "Reader": "acdd72a7-3385-48ef-bd42-f606fbee8de3",
    "Owner": "8e3af657-a8ff-443c-a75c-2fe8c4bcb635",
    "User Access Administrator": "18d7d88d-d35e-4fb5-a5c3-7773c20a72d9",
    # A few common least-privilege data-plane roles, so callers can pick
    # something narrower than Contributor when they know the workload.
    "Storage Blob Data Contributor": "ba92f5b4-2d11-453d-a403-e96b0029c9fe",
    "Key Vault Secrets User": "4633458b-17de-408a-b874-0445c86b69e6",
    "AcrPush": "8311e382-0749-4cb8-b61a-304f252e45ec",
}

# Roles we refuse to assign from the bootstrap path: they let the principal
# grant itself (or others) further access, which breaks least-privilege.
FORBIDDEN_ROLES: frozenset[str] = frozenset({"Owner", "User Access Administrator"})

# A resource-group scope: /subscriptions/<sub>/resourceGroups/<rg> and nothing
# deeper-or-shallower. Case-insensitive on the segment names (ARM is), GUID sub
# id, and no trailing path (a child-resource scope would be fine privilege-wise
# but the bootstrap only ever creates RG-scoped assignments, so keep it exact).
_RG_SCOPE_RE = re.compile(
    r"^/subscriptions/[0-9a-fA-F-]{36}/resourcegroups/[^/]+$",
    re.IGNORECASE,
)


class RiskyOperationError(RuntimeError):
    """Raised when a requested role or scope would exceed least-privilege.

    Carries a human-readable explanation *and* the safe alternative, so the
    CLI can print something actionable instead of a bare stack trace.
    """


def resolve_role_id(role: str, subscription_id: str) -> str:
    """Return the full ARM roleDefinition id for ``role``.

    ``role`` may be a friendly name from :data:`ROLE_IDS` (e.g.
    ``"Contributor"``), a bare role GUID, or an already-fully-qualified
    ``/subscriptions/.../roleDefinitions/<guid>`` path (returned untouched).
    Role assignment requires the *fully-qualified* id, which is subscription-
    scoped even for built-in roles — hence ``subscription_id``.
    """
    if role.startswith("/subscriptions/"):
        return role
    guid = ROLE_IDS.get(role, role)
    return (
        f"/subscriptions/{subscription_id}"
        f"/providers/Microsoft.Authorization/roleDefinitions/{guid}"
    )


def check_role(role: str) -> None:
    """Refuse ownership / RBAC-granting roles. No-op for anything else."""
    if role in FORBIDDEN_ROLES:
        raise RiskyOperationError(
            f"Refusing to assign the '{role}' role: it lets the identity grant "
            "itself further access, which defeats least-privilege. Use "
            "'Contributor' (the default) or a narrower data-plane role. Pass "
            "--role explicitly if you have reviewed the tradeoff and still want it."
        )


def check_scope(scope: str) -> None:
    """Require a resource-group scope; refuse subscription / mgmt-group scope."""
    if _RG_SCOPE_RE.match(scope):
        return
    if "/providers/microsoft.management/managementgroups/" in scope.lower():
        target = "a management group"
    elif "/resourcegroups/" not in scope.lower():
        target = "the whole subscription"
    else:
        target = "an unexpected scope shape"
    raise RiskyOperationError(
        f"Refusing to grant access at {target} ({scope!r}). The bootstrap only "
        "ever scopes an identity to a single, dedicated resource group so a "
        "compromised agent can't touch the rest of the subscription."
    )


def assert_safe(role: str, scope: str) -> None:
    """Run every guardrail. Raises :class:`RiskyOperationError` on the first failure."""
    check_role(role)
    check_scope(scope)
