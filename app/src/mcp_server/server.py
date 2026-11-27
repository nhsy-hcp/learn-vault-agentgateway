"""Orders MCP server: tools backed by PostgreSQL, behind a Vault JWT check.

Per-tool authorisation of agents happens in agentgateway. This server re-verifies the agent's Vault
identity JWT that the gateway passes through, so there is no static upstream credential. Its own
PostgreSQL user is a Vault dynamic credential fetched with the pod's ServiceAccount token.
"""

from __future__ import annotations

import contextvars
import logging
import os
from collections.abc import Callable
from typing import Any, Literal

import anyio
import jwt
import uvicorn
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from starlette.types import ASGIApp, Receive, Scope, Send

from mcp_server.creds import VaultDbCreds
from mcp_server.store import MemoryStore, Order, OrderNotCancellable, PostgresStore, Store

Status = Literal["pending", "shipped", "cancelled"]
MAX_LIMIT = 50  # same as the gateway guardrail; the server enforces it too
log = logging.getLogger("mcp_server")


# The caller's verified JWT claims, set per request by JwtMiddleware
current_claims: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar(
    "claims", default=None
)


def make_tools(store: Store) -> list[Callable[..., Any]]:
    async def list_orders(status: Status | None = None, limit: int = 20) -> list[Order]:
        """List orders, optionally filtered by status (newest id last)."""
        limit = max(1, min(limit, MAX_LIMIT))
        return await anyio.to_thread.run_sync(store.list_orders, status, limit)

    async def get_order(order_id: int) -> Order | None:
        """Get one order by id, or null if it does not exist."""
        return await anyio.to_thread.run_sync(store.get_order, order_id)

    async def cancel_order(order_id: int) -> Order:
        """Cancel a pending order; the calling agent is recorded in cancelled_by."""
        claims = current_claims.get() or {}
        # Defence in depth: the gateway already hides this tool from non-operators
        if claims.get("role") != "operator":
            raise ToolError("cancel_order requires role operator")
        agent = str(claims.get("agent", "unknown"))
        try:
            order = await anyio.to_thread.run_sync(store.cancel_order, order_id, agent)
        except OrderNotCancellable as exc:
            raise ToolError(str(exc)) from exc  # message shown to the agent
        log.info("cancel_order id=%d agent=%s", order_id, agent)
        return order

    async def whoami() -> dict[str, Any]:
        """Who is calling (from the verified JWT) and which database user serves the call."""
        claims = current_claims.get() or {}
        return {
            "agent": claims.get("agent"),
            "role": claims.get("role"),
            "database_user": await anyio.to_thread.run_sync(store.current_user),
        }

    return [list_orders, get_order, cancel_order, whoami]


class JwtMiddleware:
    """Accept only requests carrying a valid Vault identity JWT (forwarded by agentgateway).

    agentgateway validates the agent's JWT and passes it upstream (backend.auth.passthrough);
    checking it again here means the server cannot be called around the gateway without a token
    Vault issued for the gateway audience. Signature, iss, aud and exp are checked.
    """

    def __init__(
        self,
        app: ASGIApp,
        issuer: str,
        audience: str,
        key_resolver: Callable[[str], Any],
        leeway: int = 60,
    ) -> None:
        if not issuer or not audience:
            raise ValueError("JWT_ISSUER and JWT_AUDIENCE must be set")
        self.app = app
        self.issuer = issuer
        self.audience = audience
        self.key_resolver = key_resolver
        self.leeway = leeway

    def _verify(self, token: str) -> dict[str, Any]:
        return jwt.decode(
            token,
            self.key_resolver(token),
            algorithms=["RS256"],
            audience=self.audience,
            issuer=self.issuer,
            leeway=self.leeway,
            options={"require": ["exp", "iat", "iss", "aud", "sub"]},
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            auth = dict(scope["headers"]).get(b"authorization", b"").decode()
            scheme, _, token = auth.partition(" ")
            try:
                if scheme.lower() != "bearer" or not token:
                    raise jwt.InvalidTokenError("missing bearer token")
                # JWKS lookups may do network I/O; keep them off the event loop
                claims = await anyio.to_thread.run_sync(self._verify, token)
            except (jwt.PyJWTError, ValueError) as exc:
                log.warning("rejected request: %s", exc)
                await _unauthorized(send)
                return
            log.info("authorised agent=%s role=%s", claims.get("agent"), claims.get("role"))
            reset = current_claims.set(claims)
            try:
                await self.app(scope, receive, send)
            finally:
                current_claims.reset(reset)
            return
        await self.app(scope, receive, send)


async def _unauthorized(send: Send) -> None:
    await send(
        {
            "type": "http.response.start",
            "status": 401,
            "headers": [(b"content-type", b"application/json"), (b"www-authenticate", b"Bearer")],
        }
    )
    await send({"type": "http.response.body", "body": b'{"error":"unauthorized"}'})


def jwks_resolver(jwks_url: str) -> Callable[[str], Any]:
    """Resolve a token's signing key from a JWKS URL (keys cached, refetched on unknown kid)."""
    client = jwt.PyJWKClient(jwks_url, cache_keys=True, lifespan=300)
    return lambda token: client.get_signing_key_from_jwt(token).key


def build_server(store: Store) -> MCPServer:
    server = MCPServer(
        "orders",
        version="0.1.0",
        instructions="Orders tools: list, get and cancel orders; whoami shows the caller.",
    )
    for tool in make_tools(store):
        server.tool()(tool)
    return server


def create_app(
    issuer: str, audience: str, key_resolver: Callable[[str], Any], store: Store
) -> JwtMiddleware:
    """A fresh ASGI app (the streamable HTTP session manager can only run once per instance).

    Serves MCP 2026-07-28 (stateless per-request envelope, `server/discover`) and, for older
    clients, the 2025-11-25 initialize handshake. `stateless_http` keeps the legacy path free of
    sessions too, so any replica can answer any request.
    """
    app = build_server(store).streamable_http_app(
        stateless_http=True,
        json_response=True,
        # Host-header checks protect browsers on localhost; the gateway is the only caller here.
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
        host="0.0.0.0",  # noqa: S104
    )
    return JwtMiddleware(app, issuer, audience, key_resolver)


def store_from_env() -> Store:
    """PostgreSQL via Vault dynamic credentials when DB_HOST is set, else the in-memory fake."""
    if not os.environ.get("DB_HOST"):
        log.warning("DB_HOST not set: using the in-memory store")
        return MemoryStore()
    creds = VaultDbCreds(
        vault_addr=os.environ["VAULT_ADDR"],
        auth_role=os.environ.get("VAULT_AUTH_ROLE", "mcp-server"),
        creds_path=os.environ.get("DB_CREDS_PATH", "database/creds/mcp-orders"),
        token_file=os.environ.get("SA_TOKEN_FILE", "/var/run/secrets/vault/token"),
    )
    return PostgresStore(creds, os.environ["DB_HOST"], os.environ.get("DB_NAME", "orders"))


def main() -> None:
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO"),
        format='{"time":"%(asctime)s","level":"%(levelname)s","logger":"%(name)s","msg":"%(message)s"}',
    )
    app = create_app(
        os.environ.get("JWT_ISSUER", ""),
        os.environ.get("JWT_AUDIENCE", "mcp-gateway"),
        jwks_resolver(os.environ["JWKS_URL"]),
        store_from_env(),
    )
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8000")))  # noqa: S104


if __name__ == "__main__":
    main()
