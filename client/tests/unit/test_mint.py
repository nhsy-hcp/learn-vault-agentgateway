import base64
import json
import time

import httpx
import pytest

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


def _jwt(**claims):
    body = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode()
    return f"header.{body}.signature"


@pytest.fixture
def sidecar(tmp_path, monkeypatch):
    """A pod for reporting-agent whose sidecar wrote `content` to JWT_FILE; mint() is a stub."""
    path = tmp_path / "jwt"
    monkeypatch.setenv("JWT_FILE", str(path))
    monkeypatch.setenv("AGENT", "reporting-agent")
    monkeypatch.setattr(m, "mint", lambda agent, role="mcp-gateway": "fresh")

    def write(content: str | None) -> None:
        if content is not None:
            path.write_text(content)

    return write


def test_agent_token_uses_sidecar_file(sidecar):
    token = _jwt(agent="reporting-agent", exp=time.time() + 240)
    sidecar(token + "\n")
    assert m.agent_token("reporting-agent") == (token, "file")


@pytest.mark.parametrize(
    ("content", "agent", "role"),
    [
        (None, "reporting-agent", "mcp-gateway"),  # file not rendered yet
        ("", "reporting-agent", "mcp-gateway"),  # empty
        ("not-a-jwt", "reporting-agent", "mcp-gateway"),  # garbage
        (_jwt(agent="reporting-agent"), "reporting-agent", "mcp-gateway"),  # no exp
        (_jwt(exp=time.time() + 10), "reporting-agent", "mcp-gateway"),  # about to expire
        (_jwt(exp=time.time() - 60), "reporting-agent", "mcp-gateway"),  # expired
        (_jwt(exp=time.time() + 240), "orders-agent", "mcp-gateway"),  # not this pod's agent
        (_jwt(exp=time.time() + 240), "reporting-agent", "other-service"),  # another role
    ],
)
def test_agent_token_falls_back_to_exchange(sidecar, content, agent, role):
    sidecar(content)
    assert m.agent_token(agent, role) == ("fresh", "vault")


def test_agent_token_without_jwt_file(monkeypatch):
    monkeypatch.delenv("JWT_FILE", raising=False)
    monkeypatch.setattr(m, "mint", lambda agent, role="mcp-gateway": "fresh")
    assert m.agent_token("reporting-agent") == ("fresh", "vault")


def test_parse_args():
    assert _parse_args(["status=pending", "name=a=b", "order_id=3"]) == {
        "status": "pending",
        "name": "a=b",
        "order_id": 3,
    }
