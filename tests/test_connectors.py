"""Tests for the Jira/SAP/CRM connectors (agentx.tools.connectors)."""
from __future__ import annotations

import json

from agentx.tools.connectors import (
    crm_create_contact,
    crm_search_contacts,
    jira_create_issue,
    jira_get_issue,
    jira_search,
    sap_odata_query,
)

_JIRA_ENV = ("JIRA_BASE_URL", "JIRA_EMAIL", "JIRA_API_TOKEN")
_SAP_ENV = ("SAP_ODATA_BASE_URL", "SAP_ODATA_TOKEN", "SAP_ODATA_USERNAME", "SAP_ODATA_PASSWORD")
_CRM_ENV = ("HUBSPOT_ACCESS_TOKEN",)


def _clear(monkeypatch, names):
    for n in names:
        monkeypatch.delenv(n, raising=False)


class _FakeResponse:
    def __init__(self, payload: dict, status: int = 200):
        self._body = json.dumps(payload).encode("utf-8")
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False

    def read(self):
        return self._body


# ----- Jira -----

def test_jira_search_missing_config(monkeypatch):
    _clear(monkeypatch, _JIRA_ENV)
    result = jira_search("project = X")
    assert result["ok"] is False
    assert "not configured" in result["error"]


def test_jira_search_happy_path(monkeypatch):
    monkeypatch.setenv("JIRA_BASE_URL", "https://example.atlassian.net")
    monkeypatch.setenv("JIRA_EMAIL", "a@b.com")
    monkeypatch.setenv("JIRA_API_TOKEN", "tok")

    def fake_urlopen(req, timeout=None):
        assert "example.atlassian.net" in req.full_url
        return _FakeResponse({
            "issues": [{"key": "PROJ-1", "fields": {"summary": "Fix bug", "status": {"name": "Open"}}}],
        })

    monkeypatch.setattr("agentx.tools.connectors.urllib.request.urlopen", fake_urlopen)

    result = jira_search("project = PROJ")
    assert result["ok"] is True
    assert result["issues"] == [{"key": "PROJ-1", "summary": "Fix bug", "status": "Open"}]


def test_jira_get_issue_missing_config(monkeypatch):
    _clear(monkeypatch, _JIRA_ENV)
    assert jira_get_issue("PROJ-1")["ok"] is False


def test_jira_create_issue_missing_config(monkeypatch):
    _clear(monkeypatch, _JIRA_ENV)
    assert jira_create_issue("PROJ", "New task")["ok"] is False


# ----- SAP -----

def test_sap_odata_query_missing_config(monkeypatch):
    _clear(monkeypatch, _SAP_ENV)
    result = sap_odata_query("Products")
    assert result["ok"] is False
    assert "not configured" in result["error"]


def test_sap_odata_query_missing_credentials(monkeypatch):
    _clear(monkeypatch, _SAP_ENV)
    monkeypatch.setenv("SAP_ODATA_BASE_URL", "https://sap.example.com/odata")
    result = sap_odata_query("Products")
    assert result["ok"] is False


def test_sap_odata_query_happy_path_with_token(monkeypatch):
    _clear(monkeypatch, _SAP_ENV)
    monkeypatch.setenv("SAP_ODATA_BASE_URL", "https://sap.example.com/odata")
    monkeypatch.setenv("SAP_ODATA_TOKEN", "tok")

    def fake_urlopen(req, timeout=None):
        assert "sap.example.com/odata/Products" in req.full_url
        return _FakeResponse({"d": {"results": [{"ProductID": "1"}]}})

    monkeypatch.setattr("agentx.tools.connectors.urllib.request.urlopen", fake_urlopen)

    result = sap_odata_query("Products")
    assert result["ok"] is True
    assert result["records"] == [{"ProductID": "1"}]


# ----- CRM -----

def test_crm_search_contacts_missing_config(monkeypatch):
    _clear(monkeypatch, _CRM_ENV)
    result = crm_search_contacts("jane")
    assert result["ok"] is False
    assert "not configured" in result["error"]


def test_crm_create_contact_missing_config(monkeypatch):
    _clear(monkeypatch, _CRM_ENV)
    assert crm_create_contact("jane@example.com")["ok"] is False


def test_crm_search_contacts_happy_path(monkeypatch):
    monkeypatch.setenv("HUBSPOT_ACCESS_TOKEN", "tok")

    def fake_urlopen(req, timeout=None):
        return _FakeResponse({"results": [{"id": "1", "properties": {"email": "jane@example.com"}}]})

    monkeypatch.setattr("agentx.tools.connectors.urllib.request.urlopen", fake_urlopen)

    result = crm_search_contacts("jane")
    assert result["ok"] is True
    assert result["contacts"] == [{"id": "1", "email": "jane@example.com"}]
