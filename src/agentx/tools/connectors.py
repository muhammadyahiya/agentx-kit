"""Enterprise system connectors: Jira, SAP (generic OData), and CRM (HubSpot).

Each function reads its own credentials from environment variables and returns
a diagnostic ``{"ok": False, "error": ...}`` dict — instead of raising — when
credentials are missing or the remote call fails, matching the rest of
``agentx.tools``. Uses stdlib ``urllib.request`` only, no extra dependency.

Named ``connectors`` rather than ``enterprise`` to avoid colliding with the
unrelated ``ProjectSpec.enable_enterprise()`` scaffolding profile
(observability/guardrails/Docker/CI).
"""
from __future__ import annotations

import base64
import json
import logging
import os
import urllib.error
import urllib.parse
import urllib.request

logger = logging.getLogger(__name__)

_TIMEOUT = 15


def _request(url: str, *, method: str = "GET", headers: dict | None = None, body: dict | None = None) -> dict:
    """Shared HTTP helper: JSON in, JSON out, diagnostic dict on any failure."""
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
            raw = resp.read().decode("utf-8")
            return {"ok": True, "status": resp.status, "data": json.loads(raw) if raw else {}}
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
        return {"ok": False, "error": f"HTTP {exc.code} {exc.reason}: {detail[:500]}"}
    except urllib.error.URLError as exc:
        return {"ok": False, "error": f"URL error: {exc.reason}"}
    except json.JSONDecodeError as exc:
        return {"ok": False, "error": f"invalid JSON response: {exc}"}
    except Exception as exc:  # noqa: BLE001
        logger.warning("connector request failed for %s: %s", url, exc)
        return {"ok": False, "error": str(exc)}


# ──────────────────────────────────────────────────────────────────────────────
# Jira — Jira Cloud REST API v3
# ──────────────────────────────────────────────────────────────────────────────

def _jira_config() -> dict | None:
    base_url = os.environ.get("JIRA_BASE_URL", "").rstrip("/")
    email = os.environ.get("JIRA_EMAIL", "")
    token = os.environ.get("JIRA_API_TOKEN", "")
    if not (base_url and email and token):
        return None
    auth = base64.b64encode(f"{email}:{token}".encode()).decode()
    return {"base_url": base_url, "headers": {"Authorization": f"Basic {auth}", "Accept": "application/json"}}


def jira_search(jql: str, max_results: int = 10) -> dict:
    """Search Jira issues by JQL. Requires ``JIRA_BASE_URL``/``JIRA_EMAIL``/``JIRA_API_TOKEN``."""
    cfg = _jira_config()
    if cfg is None:
        return {"ok": False, "error": "Jira not configured (set JIRA_BASE_URL, JIRA_EMAIL, JIRA_API_TOKEN)"}
    qs = urllib.parse.urlencode({"jql": jql, "maxResults": max_results})
    result = _request(f"{cfg['base_url']}/rest/api/3/search?{qs}", headers=cfg["headers"])
    if not result["ok"]:
        return result
    issues = result["data"].get("issues", [])
    return {
        "ok": True,
        "issues": [
            {"key": i.get("key"), "summary": i.get("fields", {}).get("summary"),
             "status": i.get("fields", {}).get("status", {}).get("name")}
            for i in issues
        ],
    }


def jira_get_issue(key: str) -> dict:
    """Fetch a single Jira issue by key (e.g. ``PROJ-123``)."""
    cfg = _jira_config()
    if cfg is None:
        return {"ok": False, "error": "Jira not configured (set JIRA_BASE_URL, JIRA_EMAIL, JIRA_API_TOKEN)"}
    result = _request(f"{cfg['base_url']}/rest/api/3/issue/{urllib.parse.quote(key)}", headers=cfg["headers"])
    if not result["ok"]:
        return result
    fields = result["data"].get("fields", {})
    return {
        "ok": True, "key": result["data"].get("key"), "summary": fields.get("summary"),
        "status": fields.get("status", {}).get("name"), "assignee": (fields.get("assignee") or {}).get("displayName"),
    }


def jira_create_issue(project_key: str, summary: str, description: str = "", issue_type: str = "Task") -> dict:
    """Create a Jira issue. Requires ``JIRA_BASE_URL``/``JIRA_EMAIL``/``JIRA_API_TOKEN``."""
    cfg = _jira_config()
    if cfg is None:
        return {"ok": False, "error": "Jira not configured (set JIRA_BASE_URL, JIRA_EMAIL, JIRA_API_TOKEN)"}
    body = {
        "fields": {
            "project": {"key": project_key},
            "summary": summary,
            "issuetype": {"name": issue_type},
            **({"description": {
                "type": "doc", "version": 1,
                "content": [{"type": "paragraph", "content": [{"type": "text", "text": description}]}],
            }} if description else {}),
        }
    }
    result = _request(f"{cfg['base_url']}/rest/api/3/issue", method="POST", headers=cfg["headers"], body=body)
    if not result["ok"]:
        return result
    return {"ok": True, "key": result["data"].get("key"), "id": result["data"].get("id")}


# ──────────────────────────────────────────────────────────────────────────────
# SAP — generic OData connector (S/4HANA, Gateway, Business One Service Layer, …)
# ──────────────────────────────────────────────────────────────────────────────

def sap_odata_query(entity_set: str, query: str = "") -> dict:
    """Run a read-only OData GET against a configured SAP (or any OData) service.

    SAP has no single universal REST API — most integrations go through an
    OData service (S/4HANA Cloud, on-prem Gateway, Business One Service
    Layer, …). This issues ``GET {SAP_ODATA_BASE_URL}/{entity_set}?{query}``.

    Requires ``SAP_ODATA_BASE_URL`` plus either ``SAP_ODATA_TOKEN`` (bearer) or
    ``SAP_ODATA_USERNAME``/``SAP_ODATA_PASSWORD`` (basic auth).
    """
    base_url = os.environ.get("SAP_ODATA_BASE_URL", "").rstrip("/")
    if not base_url:
        return {"ok": False, "error": "SAP not configured (set SAP_ODATA_BASE_URL and credentials)"}

    token = os.environ.get("SAP_ODATA_TOKEN", "")
    username = os.environ.get("SAP_ODATA_USERNAME", "")
    password = os.environ.get("SAP_ODATA_PASSWORD", "")
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    elif username and password:
        auth = base64.b64encode(f"{username}:{password}".encode()).decode()
        headers["Authorization"] = f"Basic {auth}"
    else:
        return {"ok": False, "error": "SAP not configured (set SAP_ODATA_TOKEN or SAP_ODATA_USERNAME/SAP_ODATA_PASSWORD)"}

    qs = f"?{query}" if query and not query.startswith("?") else query
    result = _request(f"{base_url}/{entity_set}{qs}", headers=headers)
    if not result["ok"]:
        return result
    data = result["data"]
    records = data.get("d", {}).get("results", data.get("value", data))
    return {"ok": True, "records": records}


# ──────────────────────────────────────────────────────────────────────────────
# CRM — HubSpot CRM API v3
# ──────────────────────────────────────────────────────────────────────────────

def _hubspot_headers() -> dict | None:
    token = os.environ.get("HUBSPOT_ACCESS_TOKEN", "")
    if not token:
        return None
    return {"Authorization": f"Bearer {token}", "Accept": "application/json"}


def crm_search_contacts(query: str) -> dict:
    """Search HubSpot CRM contacts by free-text query. Requires ``HUBSPOT_ACCESS_TOKEN``."""
    headers = _hubspot_headers()
    if headers is None:
        return {"ok": False, "error": "CRM not configured (set HUBSPOT_ACCESS_TOKEN)"}
    result = _request(
        "https://api.hubapi.com/crm/v3/objects/contacts/search",
        method="POST", headers=headers,
        body={"query": query, "limit": 10, "properties": ["email", "firstname", "lastname"]},
    )
    if not result["ok"]:
        return result
    contacts = [
        {"id": r.get("id"), **r.get("properties", {})}
        for r in result["data"].get("results", [])
    ]
    return {"ok": True, "contacts": contacts}


def crm_create_contact(email: str, firstname: str = "", lastname: str = "") -> dict:
    """Create a HubSpot CRM contact. Requires ``HUBSPOT_ACCESS_TOKEN``."""
    headers = _hubspot_headers()
    if headers is None:
        return {"ok": False, "error": "CRM not configured (set HUBSPOT_ACCESS_TOKEN)"}
    props = {"email": email}
    if firstname:
        props["firstname"] = firstname
    if lastname:
        props["lastname"] = lastname
    result = _request(
        "https://api.hubapi.com/crm/v3/objects/contacts",
        method="POST", headers=headers, body={"properties": props},
    )
    if not result["ok"]:
        return result
    return {"ok": True, "id": result["data"].get("id")}
