import json

import httpx

from agent_client import mint as m
from agent_client.client import _parse_args


def test_forge_keeps_signature_and_changes_claim():
    token = m.forge("eyJhbGciOiJSUzI1NiJ9.eyJyb2xlIjoicmVhZGVyIn0.c2ln", role="operator")
    header, _, sig = token.split(".")
    assert (header, sig) == ("eyJhbGciOiJSUzI1NiJ9", "c2ln")
    assert m.decode_claims(token) == {"role": "operator"}


def test_service_account_token_from_file(tmp_path, monkeypatch):
    f = tmp_path / "token"
    f.write_text("sa-jwt\n")
    monkeypatch.setenv("SA_TOKEN_FILE", str(f))
    assert m.service_account_token("reporting-agent") == "sa-jwt"


def test_mint_exchanges_sa_token(monkeypatch):
    monkeypatch.setattr(m, "service_account_token", lambda agent: f"sa-{agent}")
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path))
        if request.url.path == "/v1/auth/kubernetes/login":
            assert json.loads(request.content) == {"role": "orders-agent", "jwt": "sa-orders-agent"}
            return httpx.Response(200, json={"auth": {"client_token": "vt"}})
        assert request.headers["x-vault-token"] == "vt"
        return httpx.Response(200, json={"data": {"token": "jwt"}})

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://vault")
    assert m.mint("orders-agent", client=client) == "jwt"
    assert seen == [
        ("POST", "/v1/auth/kubernetes/login"),
        ("GET", "/v1/identity/oidc/token/mcp-gateway"),
    ]


def test_parse_args():
    assert _parse_args(["status=pending", "name=a=b", "order_id=3"]) == {
        "status": "pending",
        "name": "a=b",
        "order_id": 3,
    }
