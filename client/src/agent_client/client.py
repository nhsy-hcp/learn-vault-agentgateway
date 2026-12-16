"""Call MCP tools through agentgateway as an agent, with its Vault JWT (sidecar file or a fresh exchange).

Defaults to MCP 2026-07-28 (`mode=auto`: `server/discover`, stateless per-request envelope);
`--mode legacy` forces the 2025-11-25 initialize handshake to show version negotiation.

`--server` picks the gateway endpoint: orders (/orders/mcp, default), terraform (/terraform/mcp) or
playground (/mcp, the copy of orders that the admin UI's MCP Playground calls).

Examples:
    agent-client --agent reporting-agent list
    agent-client --agent orders-agent call cancel_order order_id=3
    agent-client --agent infra-agent --server terraform call get_latest_provider_version \
        namespace=hashicorp name=vault
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.exceptions import MCPError

from agent_client.log import log_event, log_token
from agent_client.mint import agent_token
from agent_client.session import SESSION_HEADER, session_id

DEFAULT_GATEWAY_URL = "http://localhost:13000"  # k3d maps agentgateway to the laptop
# One MCP endpoint per server on the gateway
SERVERS = {"orders": "/orders/mcp", "terraform": "/terraform/mcp", "playground": "/mcp"}


def gateway_url(server: str = "orders") -> str:
    """agentgateway's MCP endpoint for `server`; agent pods set MCP_GATEWAY_URL to the in-cluster Service."""
    if server not in SERVERS:
        raise ValueError(f"unknown server {server!r} (one of {', '.join(SERVERS)})")
    base = os.environ.get("MCP_GATEWAY_URL", DEFAULT_GATEWAY_URL).rstrip("/")
    # MCP_GATEWAY_URL is the gateway's base URL; tolerate an old value that still names an endpoint
    for path in sorted(SERVERS.values(), key=len, reverse=True):
        if base.endswith(path):
            base = base[: -len(path)]
            break
    return base + SERVERS[server]


@asynccontextmanager
async def connect(
    token: str, mode: str = "auto", url: str | None = None, session: str | None = None
) -> AsyncIterator[Client]:
    """An MCP client that sends `token` as Bearer (and the session id) on every request."""
    headers = {"authorization": f"Bearer {token}"}
    if session:
        headers[SESSION_HEADER] = session
    async with httpx2.AsyncClient(headers=headers, timeout=30) as http:
        # Stateless upstream: there is no session to DELETE on close
        transport = streamable_http_client(
            url or gateway_url(), http_client=http, terminate_on_close=False
        )
        async with Client(transport, mode=mode) as client:
            yield client


async def list_tools(
    token: str, mode: str = "auto", session: str | None = None, url: str | None = None
) -> tuple[str, list[str]]:
    async with connect(token, mode, url, session=session) as client:
        tools = await client.list_tools()
        return client.protocol_version, [t.name for t in tools.tools]


async def call_tool(
    token: str,
    name: str,
    arguments: dict[str, Any],
    mode: str = "auto",
    session: str | None = None,
    url: str | None = None,
):
    """Call one tool; a JSON-RPC error (e.g. a denied tool) is raised as MCPError."""
    error: MCPError | None = None
    async with connect(token, mode, url, session=session) as client:
        try:
            return await client.call_tool(name, arguments)
        except MCPError as exc:
            # Raise outside the client context so it is not wrapped in task-group exception groups
            error = exc
    raise error


def _parse_args(pairs: list[str]) -> dict[str, Any]:
    """key=value pairs; values that parse as JSON (numbers, true, null) keep that type."""
    out: dict[str, Any] = {}
    for pair in pairs:
        key, sep, value = pair.partition("=")
        if not sep:
            raise SystemExit(f"argument {pair!r} must be key=value")
        try:
            out[key] = json.loads(value)
        except ValueError:
            out[key] = value
    return out


def _cause(exc: BaseException) -> str:
    """The first real error inside the SDK's nested task-group exception groups."""
    while isinstance(exc, BaseExceptionGroup):
        exc = exc.exceptions[0]
    return f"{type(exc).__name__}: {exc}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--agent", default=os.environ.get("AGENT", "reporting-agent"))
    parser.add_argument("--mode", default="auto", help="auto (2026-07-28) | legacy (handshake)")
    parser.add_argument(
        "--server",
        default=os.environ.get("MCP_SERVER", "orders"),
        choices=sorted(SERVERS),
        help="gateway endpoint: orders (/orders/mcp), terraform (/terraform/mcp), playground (/mcp)",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="list the tools this agent may use")
    call = sub.add_parser("call", help="call a tool")
    call.add_argument("tool")
    call.add_argument("args", nargs="*", metavar="key=value")
    args = parser.parse_args(argv)
    session = session_id()
    url = gateway_url(args.server)
    who = {"agent": args.agent, "session": session}

    try:
        token, source = agent_token(args.agent)
    except (FileNotFoundError, subprocess.CalledProcessError, httpx.HTTPError) as exc:
        print(json.dumps({"agent": args.agent, "error": f"token exchange failed: {exc}"}))
        log_event("token_exchange_failed", **who, error=str(exc))
        return 3
    log_token(token, source, **who)
    if args.cmd == "list":
        try:
            version, names = asyncio.run(list_tools(token, args.mode, session, url=url))
        except Exception as exc:
            log_event("call_failed", **who, server=args.server, error=_cause(exc))
            raise
        log_event("tools_listed", **who, server=args.server, protocol=version, tools=names)
        print(
            json.dumps(
                {"agent": args.agent, "session": session, "protocol": version, "tools": names}
            )
        )
        return 0
    arguments = _parse_args(args.args)
    request = who | {"server": args.server, "tool": args.tool, "arguments": arguments}
    try:
        result = asyncio.run(
            call_tool(
                token,
                args.tool,
                arguments,
                args.mode,
                session,
                url=url,
            )
        )
    except MCPError as err:
        log_event("tool_refused", **request, error=str(err))
        print(
            json.dumps(
                {"agent": args.agent, "session": session, "tool": args.tool, "error": str(err)}
            )
        )
        return 2
    except Exception as exc:
        log_event("call_failed", **request, error=_cause(exc))
        raise
    out: dict[str, Any] = {
        "agent": args.agent,
        "session": session,
        "tool": args.tool,
        "isError": result.is_error,
    }
    if result.structured_content is not None and not result.is_error:
        out["result"] = result.structured_content.get("result", result.structured_content)
    else:
        out["text"] = " ".join(getattr(c, "text", "") for c in result.content)
    print(json.dumps(out))
    log_event("tool_error" if result.is_error else "tool_called", **(request | out))
    return 1 if result.is_error else 0


if __name__ == "__main__":
    sys.exit(main())
