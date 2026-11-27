"""Call MCP tools through agentgateway as an agent, with a freshly minted Vault JWT.

Defaults to MCP 2026-07-28 (`mode=auto`: `server/discover`, stateless per-request envelope);
`--mode legacy` forces the 2025-11-25 initialize handshake to show version negotiation.

Examples:
    agent-client --agent reporting-agent list
    agent-client --agent orders-agent call cancel_order order_id=3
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

from agent_client.mint import mint
from agent_client.session import SESSION_HEADER, session_id

DEFAULT_GATEWAY_URL = "http://localhost:13000/mcp"
DEFAULT_STANDALONE_URL = "http://127.0.0.1:14000/mcp"  # k3d maps it to the laptop


def default_gateway() -> str:
    """AGENT_GATEWAY (controller | standalone): standalone unless the lab deploys the controller."""
    return os.environ.get("AGENT_GATEWAY", "controller")


def gateway_url(gateway: str | None = None) -> str:
    """MCP endpoint of the controller-managed gateway or of the standalone one."""
    if (gateway or default_gateway()) == "standalone":
        return os.environ.get("STANDALONE_MCP_URL", DEFAULT_STANDALONE_URL)
    return os.environ.get("MCP_GATEWAY_URL", DEFAULT_GATEWAY_URL)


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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--agent", default=os.environ.get("AGENT", "reporting-agent"))
    parser.add_argument("--mode", default="auto", help="auto (2026-07-28) | legacy (handshake)")
    parser.add_argument(
        "--gateway",
        choices=["controller", "standalone"],
        default=default_gateway(),
        help="controller-managed or standalone gateway (default: AGENT_GATEWAY, else controller)",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="list the tools this agent may use")
    call = sub.add_parser("call", help="call a tool")
    call.add_argument("tool")
    call.add_argument("args", nargs="*", metavar="key=value")
    args = parser.parse_args(argv)
    session = session_id()

    try:
        token = mint(args.agent)
    except (FileNotFoundError, subprocess.CalledProcessError, httpx.HTTPError) as exc:
        print(json.dumps({"agent": args.agent, "error": f"token exchange failed: {exc}"}))
        return 3
    if args.cmd == "list":
        version, names = asyncio.run(
            list_tools(token, args.mode, session, gateway_url(args.gateway))
        )
        print(
            json.dumps(
                {"agent": args.agent, "session": session, "protocol": version, "tools": names}
            )
        )
        return 0
    try:
        result = asyncio.run(
            call_tool(
                token,
                args.tool,
                _parse_args(args.args),
                args.mode,
                session,
                url=gateway_url(args.gateway),
            )
        )
    except MCPError as err:
        print(
            json.dumps(
                {"agent": args.agent, "session": session, "tool": args.tool, "error": str(err)}
            )
        )
        return 2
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
    return 1 if result.is_error else 0


if __name__ == "__main__":
    sys.exit(main())
