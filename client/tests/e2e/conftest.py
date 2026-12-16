"""Shared helpers for the e2e scenarios. Needs the running lab (`task all`)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import httpx
import pytest

from agent_client.client import gateway_url
from agent_client.mint import mint

# agentgateway in front of the MCP server: namespace, Deployment and pod label (bypass and log scenarios)
GATEWAY = {"ns": "gateway", "deploy": "agentgateway", "label": "agentgateway"}

MODERN = "2026-07-28"
META = {
    "io.modelcontextprotocol/protocolVersion": MODERN,
    "io.modelcontextprotocol/clientInfo": {"name": "e2e", "version": "0"},
    "io.modelcontextprotocol/clientCapabilities": {},
}


def rpc(
    token: str | None,
    method: str,
    headers: dict | None = None,
    server: str = "orders",
    **params,
) -> httpx.Response:
    """One raw MCP 2026-07-28 request to the gateway (no SDK), so status codes stay visible."""
    hdrs = {
        "content-type": "application/json",
        "accept": "application/json, text/event-stream",
        "mcp-protocol-version": MODERN,
        "mcp-method": method,
    }
    if "name" in params:
        hdrs["mcp-name"] = str(params["name"])
    if token:
        hdrs["authorization"] = f"Bearer {token}"
    hdrs |= headers or {}
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": {**params, "_meta": META}}
    return httpx.post(gateway_url(server), json=body, headers=hdrs, timeout=15)


def payload(resp: httpx.Response) -> dict:
    """JSON-RPC message from a JSON or single-event SSE response."""
    if resp.headers.get("content-type", "").startswith("text/event-stream"):
        data = [ln[5:].strip() for ln in resp.text.splitlines() if ln.startswith("data:")]
        return json.loads(data[-1])
    return resp.json()


def kubectl(*args: str, check: bool = True, timeout: int = 120) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["kubectl", *args], check=check, capture_output=True, text=True, timeout=timeout
    )


def agent_cli(agent: str, *args: str) -> tuple[int, dict]:
    """Run agent-client inside the agent's pod (it holds its projected SA token and the sidecar-rendered JWT)."""
    out = kubectl(
        "exec", "-n", "agents", f"deploy/{agent}", "--", "agent-client", *args, check=False
    )
    return out.returncode, json.loads(out.stdout.strip().splitlines()[-1])


# Function-scoped: each scenario gets a fresh JWT whatever the run's length; minting is cheap
@pytest.fixture
def reporting_token() -> str:
    return mint("reporting-agent")


@pytest.fixture
def orders_token() -> str:
    return mint("orders-agent")


@pytest.fixture
def llm_token() -> str:
    return mint("llm-agent")


@pytest.fixture
def infra_token() -> str:
    return mint("infra-agent")


def psql(sql: str) -> str:
    """Run SQL as the postgres superuser inside the PostgreSQL pod (inspection only)."""
    out = kubectl(
        "exec", "-n", "postgres", "deploy/postgres", "--",
        "psql", "-U", "postgres", "-d", "orders", "-Atc", sql,
    )  # fmt: skip
    return out.stdout.strip()


def vault(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    """scripts/vault.sh: a vault CLI command in vault-0 with the root token (sent on stdin)."""
    script = Path(__file__).resolve().parents[3] / "scripts" / "vault.sh"
    return subprocess.run(
        [str(script), *args],
        check=check,
        capture_output=True,
        text=True,
        timeout=60,
        cwd=script.parents[1],
    )
