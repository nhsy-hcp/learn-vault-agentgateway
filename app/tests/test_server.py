import asyncio
import time

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from mcp.server.mcpserver.exceptions import ToolError

from mcp_server.server import create_app, current_claims, make_tools
from mcp_server.store import MemoryStore

ISSUER = "http://vault.test/v1/identity/oidc"
AUDIENCE = "mcp-gateway"
SIGNING_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def make_token(key=SIGNING_KEY, **overrides) -> str:
    now = int(time.time())
    claims = {
        "iss": ISSUER,
        "aud": AUDIENCE,
        "sub": "entity-1",
        "agent": "orders-agent",
        "role": "operator",
        "iat": now,
        "exp": now + 300,
    } | overrides
    return jwt.encode(claims, key, algorithm="RS256")


TOKEN = make_token()
STORE = MemoryStore()
HEADERS = {
    "accept": "application/json, text/event-stream",
    "content-type": "application/json",
}
INIT = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "0"},
    },
}


MODERN = "2026-07-28"
META = {
    "io.modelcontextprotocol/protocolVersion": MODERN,
    "io.modelcontextprotocol/clientInfo": {"name": "test", "version": "0"},
    "io.modelcontextprotocol/clientCapabilities": {},
}


def modern(id_: int, method: str, **params: object) -> tuple[dict, dict]:
    """A 2026-07-28 request: self-contained envelope in _meta, routing headers mirrored."""
    headers = {"mcp-protocol-version": MODERN, "mcp-method": method}
    if "name" in params:
        headers["mcp-name"] = str(params["name"])
    body = {"jsonrpc": "2.0", "id": id_, "method": method, "params": {**params, "_meta": META}}
    return body, headers


async def _post(body: dict, key: str | None, extra: dict | None = None) -> httpx.Response:
    app = create_app(ISSUER, AUDIENCE, lambda _token: SIGNING_KEY.public_key(), STORE)
    headers = dict(HEADERS) | (extra or {})
    if key is not None:
        headers["authorization"] = f"Bearer {key}"
    # The streamable HTTP session manager needs its lifespan running
    async with app.app.router.lifespan_context(app.app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.post("/mcp", json=body, headers=headers)


def post(body: dict, key: str | None = TOKEN, extra: dict | None = None) -> httpx.Response:
    return asyncio.run(_post(body, key, extra))


def test_missing_token_is_rejected():
    assert post(INIT, key=None).status_code == 401


def test_garbage_token_is_rejected():
    assert post(INIT, key="nope").status_code == 401


@pytest.mark.parametrize(
    "token",
    [
        make_token(key=OTHER_KEY),
        make_token(aud="other-service"),
        make_token(iss="http://evil/v1/identity/oidc"),
        make_token(exp=int(time.time()) - 600),
    ],
    ids=["wrong-signer", "wrong-aud", "wrong-iss", "expired"],
)
def test_invalid_tokens_are_rejected(token):
    assert post(INIT, key=token).status_code == 401


def test_initialize_with_valid_jwt():
    resp = post(INIT)
    assert resp.status_code == 200
    assert resp.json()["result"]["serverInfo"]["name"] == "orders"


def test_tools_list():
    resp = post({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    names = {t["name"] for t in resp.json()["result"]["tools"]}
    assert names == {"list_orders", "get_order", "cancel_order", "whoami"}


def call(name: str, **arguments) -> dict:
    body = {
        "jsonrpc": "2.0",
        "id": 3,
        "method": "tools/call",
        "params": {"name": name, "arguments": arguments},
    }
    return post(body).json()["result"]


def test_tool_call_whoami_uses_jwt_claims():
    result = call("whoami")
    assert result["structuredContent"] == {
        "agent": "orders-agent",
        "role": "operator",
        "database_user": "memory",
    }


def test_tool_call_list_orders_filters_by_status():
    orders = call("list_orders", status="shipped")["structuredContent"]["result"]
    assert [o["customer"] for o in orders] == ["globex"]


def test_cancel_order_records_calling_agent():
    store = MemoryStore()
    *_, cancel_order, _ = make_tools(store)

    async def run():
        current_claims.set({"agent": "orders-agent", "role": "operator"})
        return await cancel_order(1)

    order = asyncio.run(run())
    assert (order["status"], order["cancelled_by"]) == ("cancelled", "orders-agent")


def test_cancel_order_not_pending_is_a_tool_error():
    result = call("cancel_order", order_id=2)
    assert result["isError"] is True
    assert "not pending" in result["content"][0]["text"]


def test_missing_issuer_refused():
    with pytest.raises(ValueError):
        create_app("", AUDIENCE, lambda _t: None, STORE)


def test_modern_discover():
    body, headers = modern(1, "server/discover")
    resp = post(body, extra=headers)
    assert resp.status_code == 200
    result = resp.json()["result"]
    assert MODERN in result["supportedVersions"]
    assert "mcp-session-id" not in resp.headers


def test_modern_tools_call_without_initialize():
    body, headers = modern(2, "tools/call", name="get_order", arguments={"order_id": 1})
    result = post(body, extra=headers).json()["result"]
    assert result["resultType"] == "complete"
    assert result["structuredContent"]["result"]["customer"] == "acme-ltd"


def test_modern_header_body_mismatch_rejected():
    body, headers = modern(3, "tools/call", name="get_order", arguments={"order_id": 1})
    headers["mcp-name"] = "cancel_order"
    resp = post(body, extra=headers)
    assert resp.json()["error"]["code"] == -32020


def test_modern_missing_token_rejected():
    body, headers = modern(4, "server/discover")
    assert post(body, key=None, extra=headers).status_code == 401


def test_cancel_order_refused_for_reader_even_past_the_gateway():
    store = MemoryStore()
    *_, cancel_order, _ = make_tools(store)

    async def run():
        current_claims.set({"agent": "reporting-agent", "role": "reader"})
        return await cancel_order(1)

    with pytest.raises(ToolError, match="requires role operator"):
        asyncio.run(run())
    assert store.orders[1]["status"] == "pending"
