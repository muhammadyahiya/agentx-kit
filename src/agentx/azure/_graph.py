"""A tiny Microsoft Graph REST client — just enough for identity bootstrap.

Creating an Entra ID app registration + service principal (and attaching a
federated credential or, for local dev, a client secret) goes through
Microsoft Graph, *not* the ARM management plane. The official ``msgraph-sdk``
is a large, fully-async, Kiota-generated dependency; pulling it in for four
POST calls would be out of proportion to what the bootstrap needs.

So this module speaks Graph's REST API directly. It gets a bearer token from
whatever azure-identity credential the caller already has (an
``AzureCliCredential`` in the normal "human ran ``az login``" flow) and issues
plain HTTPS calls with :mod:`urllib` from the standard library — no third-party
HTTP dependency, and trivially mockable in tests (patch :meth:`GraphClient._request`).

Every method maps 1:1 to a documented Graph endpoint:

* ``POST /applications``                          → :meth:`create_application`
* ``POST /servicePrincipals``                     → :meth:`create_service_principal`
* ``POST /applications/{id}/federatedIdentityCredentials`` → :meth:`add_federated_credential`
* ``POST /applications/{id}/addPassword``         → :meth:`add_password`
* ``DELETE /applications/{id}``                   → :meth:`delete_application`
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

from ._logging import log_operation

GRAPH_BASE = "https://graph.microsoft.com/v1.0"
GRAPH_SCOPE = "https://graph.microsoft.com/.default"


class GraphError(RuntimeError):
    """A non-2xx response from Microsoft Graph, with the parsed error body."""

    def __init__(self, status: int, message: str, body: Any = None) -> None:
        super().__init__(f"Graph API error {status}: {message}")
        self.status = status
        self.body = body


class GraphClient:
    """Minimal Graph client backed by an azure-identity credential.

    Args:
        credential: Any azure-identity credential exposing ``get_token(scope)``
            (e.g. ``AzureCliCredential``). The token is fetched lazily and
            cached on the credential's own side, so we re-request per call and
            let azure-identity handle refresh.
        base_url: Override the Graph endpoint (sovereign clouds / tests).
    """

    def __init__(self, credential: Any, base_url: str = GRAPH_BASE) -> None:
        self._credential = credential
        self._base_url = base_url.rstrip("/")

    # ---- transport ----------------------------------------------------

    def _token(self) -> str:
        return self._credential.get_token(GRAPH_SCOPE).token

    def _request(self, method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        """Issue one Graph call. Returns the parsed JSON (``{}`` for 204)."""
        url = f"{self._base_url}{path}"
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Authorization", f"Bearer {self._token()}")
        req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req) as resp:  # noqa: S310 - fixed https Graph host
                raw = resp.read()
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:  # pragma: no cover - network path
            raw = exc.read()
            parsed = None
            message = exc.reason
            if raw:
                try:
                    parsed = json.loads(raw)
                    message = parsed.get("error", {}).get("message", message)
                except json.JSONDecodeError:
                    message = raw.decode(errors="replace")
            raise GraphError(exc.code, message, parsed) from exc

    # ---- application / service principal ------------------------------

    @log_operation("graph")
    def create_application(self, display_name: str) -> dict[str, Any]:
        """Create an app registration. Returns the app object (has ``id`` + ``appId``)."""
        return self._request("POST", "/applications", {"displayName": display_name})

    @log_operation("graph")
    def create_service_principal(self, app_id: str) -> dict[str, Any]:
        """Create the service principal for ``app_id`` (the client/appId GUID).

        The service principal — not the application object — is what receives
        the RBAC role assignment; its ``id`` is the principal object id.
        """
        return self._request("POST", "/servicePrincipals", {"appId": app_id})

    @log_operation("graph")
    def add_federated_credential(
        self,
        app_object_id: str,
        *,
        name: str,
        subject: str,
        issuer: str,
        audiences: list[str] | None = None,
        description: str = "",
    ) -> dict[str, Any]:
        """Attach an OIDC federated identity credential to the application.

        This is the passwordless path: a CI provider (GitHub Actions, etc.)
        presents its own OIDC token and Entra ID trusts it for ``subject``.
        No secret is ever created or stored.
        """
        body = {
            "name": name,
            "issuer": issuer,
            "subject": subject,
            "description": description,
            "audiences": audiences or ["api://AzureADTokenExchange"],
        }
        path = f"/applications/{app_object_id}/federatedIdentityCredentials"
        return self._request("POST", path, body)

    @log_operation("graph")
    def add_password(self, app_object_id: str, *, display_name: str) -> dict[str, Any]:
        """Add a client secret to the application. Returns the object incl. ``secretText``.

        ``secretText`` is only ever returned on this create call — Graph never
        echoes it again. The caller must treat it as write-once and must not
        log it (the bootstrap writes it straight to ``.env`` and prints only a
        warning).
        """
        path = f"/applications/{app_object_id}/addPassword"
        body = {"passwordCredential": {"displayName": display_name}}
        return self._request("POST", path, body)

    @log_operation("graph")
    def delete_application(self, app_object_id: str) -> None:
        """Delete the app registration (cascades to its service principal)."""
        self._request("DELETE", f"/applications/{app_object_id}")
