"""Unit tests for agentx.azure._graph.GraphClient (transport mocked)."""
from __future__ import annotations

import io
import json
import urllib.error

import pytest

from agentx.azure._graph import GraphClient, GraphError


class FakeCredential:
    def get_token(self, *_scopes):
        return type("T", (), {"token": "fake-token"})()


def test_methods_hit_the_right_endpoints(monkeypatch):
    client = GraphClient(FakeCredential())
    seen: list[tuple] = []

    def fake_request(method, path, body=None):
        seen.append((method, path, body))
        return {"id": "obj-1", "appId": "app-1", "name": (body or {}).get("name")}

    monkeypatch.setattr(client, "_request", fake_request)

    client.create_application("demo-agent")
    client.create_service_principal("app-1")
    client.add_federated_credential("obj-1", name="fc", subject="repo:o/r:ref:x", issuer="iss")
    client.add_password("obj-1", display_name="local")
    client.delete_application("obj-1")

    methods = [(m, p) for m, p, _ in seen]
    assert methods == [
        ("POST", "/applications"),
        ("POST", "/servicePrincipals"),
        ("POST", "/applications/obj-1/federatedIdentityCredentials"),
        ("POST", "/applications/obj-1/addPassword"),
        ("DELETE", "/applications/obj-1"),
    ]
    # federated credential defaults the token-exchange audience
    fed_body = seen[2][2]
    assert fed_body["audiences"] == ["api://AzureADTokenExchange"]
    assert fed_body["issuer"] == "iss"


def test_request_parses_json(monkeypatch):
    client = GraphClient(FakeCredential())

    class FakeResp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_urlopen(req):
        assert req.get_header("Authorization") == "Bearer fake-token"
        return FakeResp(json.dumps({"id": "x"}).encode())

    monkeypatch.setattr("agentx.azure._graph.urllib.request.urlopen", fake_urlopen)
    assert client._request("POST", "/applications", {"displayName": "d"}) == {"id": "x"}


def test_request_raises_graph_error(monkeypatch):
    client = GraphClient(FakeCredential())

    def fake_urlopen(req):
        raise urllib.error.HTTPError(
            "https://graph", 403,
            "Forbidden", {},
            io.BytesIO(json.dumps({"error": {"message": "Insufficient privileges"}}).encode()),
        )

    monkeypatch.setattr("agentx.azure._graph.urllib.request.urlopen", fake_urlopen)
    with pytest.raises(GraphError) as exc:
        client._request("POST", "/applications", {})
    assert exc.value.status == 403
    assert "Insufficient privileges" in str(exc.value)
