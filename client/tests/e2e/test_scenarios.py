"""End-to-end scenarios S1-S46 on the running lab; `task demo:<group>` runs one group verbosely."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import os
import subprocess
import time
import uuid
from pathlib import Path

import httpx
import pytest
from conftest import GATEWAY, MODERN, agent_cli, kubectl, payload, psql, rpc, vault
from mcp.shared.exceptions import MCPError

from agent_client.client import call_tool, gateway_url, list_tools
from agent_client.mint import decode_claims, forge, mint, vault_addr
from agent_client.session import SESSION_HEADER

WHOAMI = {"name": "whoami", "arguments": {}}


# --- authentication ---------------------------------------------------------------------------


def test_auth_no_token_401():
    """S1: no token, no entry."""
    assert rpc(None, "server/discover").status_code == 401


def test_exchange_claims(reporting_token):
    """S2: the Vault JWT carries the role from Vault entity metadata and the pod's namespace."""
    claims = decode_claims(reporting_token)
    assert claims["iss"] == "http://vault.vault.svc.cluster.local:8200/v1/identity/oidc"
    assert claims["aud"] == "mcp-gateway"
    assert (claims["agent"], claims["role"], claims["k8s_namespace"]) == (
        "reporting-agent",
        "reader",
        "agents",
    )
    assert claims["exp"] - claims["iat"] == 900


def test_audience_wrong_aud_401():
    """S3: a JWT minted for another audience is refused."""
    assert rpc(mint("reporting-agent", role="other-service"), "server/discover").status_code == 401


def test_forged_role_claim_401(reporting_token):
    """S4: changing the role claim breaks the signature."""
    forged = forge(reporting_token, role="operator")
    assert rpc(forged, "server/discover").status_code == 401


def test_exchange_wrong_serviceaccount_refused():
    """S6: reporting-agent's SA token cannot log in to Vault as orders-agent."""
    sa = kubectl("create", "token", "reporting-agent", "-n", "agents", "--audience", "vault").stdout
    resp = httpx.post(
        f"{vault_addr()}/v1/auth/kubernetes/login", json={"role": "orders-agent", "jwt": sa.strip()}
    )
    assert resp.status_code in (400, 403)


def test_exchange_wrong_sa_audience_refused():
    """S7: a ServiceAccount token for the API server audience is not accepted by Vault."""
    sa = kubectl("create", "token", "reporting-agent", "-n", "agents").stdout
    resp = httpx.post(
        f"{vault_addr()}/v1/auth/kubernetes/login",
        json={"role": "reporting-agent", "jwt": sa.strip()},
    )
    assert resp.status_code in (400, 403)


@pytest.mark.slow
def test_expiry_short_ttl_token_401():
    """S5: a 5 s token is accepted, then refused once exp + the gateway's 60 s skew has passed."""
    token = mint("reporting-agent", role="mcp-gateway-short")
    assert rpc(token, "server/discover").status_code == 200
    deadline = time.time() + 120
    while time.time() < deadline:
        if rpc(token, "server/discover").status_code == 401:
            return
        time.sleep(5)
    pytest.fail("short-TTL token still accepted after 120 s")


def test_revocation_deleted_pod_token_refused():
    """S8: a pod-bound SA token stops working at Vault once its pod is gone."""
    pod = kubectl(
        "get",
        "pod",
        "-n",
        "agents",
        "-l",
        "app.kubernetes.io/name=reporting-agent",
        "-o",
        "jsonpath={.items[0].metadata.name}",
    ).stdout
    sa = kubectl("exec", "-n", "agents", pod, "--", "cat", "/var/run/secrets/vault/token").stdout
    login = {"role": "reporting-agent", "jwt": sa.strip()}
    assert httpx.post(f"{vault_addr()}/v1/auth/kubernetes/login", json=login).status_code == 200
    try:
        kubectl("delete", "pod", "-n", "agents", pod, "--wait=true")
        resp = httpx.post(f"{vault_addr()}/v1/auth/kubernetes/login", json=login)
        assert resp.status_code == 403
    finally:
        # Later pod scenarios need the replacement pod
        kubectl("rollout", "status", "deploy/reporting-agent", "-n", "agents", "--timeout=2m")


# --- per-tool RBAC on MCP 2026-07-28 ------------------------------------------------------------

READ_TOOLS = {"get_order", "list_orders", "whoami"}


def tool_names(token: str) -> set[str]:
    return {t["name"] for t in payload(rpc(token, "tools/list"))["result"]["tools"]}


def test_rbac_reader_sees_only_read_tools(reporting_token):
    """S9: tools/list for a reader hides cancel_order."""
    resp = rpc(reporting_token, "tools/list")
    assert resp.status_code == 200
    assert tool_names(reporting_token) == READ_TOOLS
    assert "mcp-session-id" not in resp.headers  # 2026-07-28: no protocol sessions


def test_rbac_reader_list_orders_from_postgres(reporting_token):
    """S10: a reader lists orders; the rows come from PostgreSQL."""
    result = payload(
        rpc(reporting_token, "tools/call", name="list_orders", arguments={"status": "shipped"})
    )["result"]
    assert result["isError"] is False
    assert {o["customer"] for o in result["structuredContent"]["result"]} >= {"globex"}


def test_rbac_deny_reader_cancel_order(reporting_token):
    """S11: a reader calling cancel_order gets HTTP 400 / -32602, as if the tool did not exist."""
    resp = rpc(reporting_token, "tools/call", name="cancel_order", arguments={"order_id": 1})
    assert resp.status_code == 400
    assert payload(resp)["error"]["code"] == -32602


def test_rbac_deny_header_spoofing(reporting_token):
    """S12: Mcp-Name says get_order but the body calls cancel_order: never executed."""
    resp = rpc(
        reporting_token,
        "tools/call",
        headers={"mcp-name": "get_order"},
        name="cancel_order",
        arguments={"order_id": 1},
    )
    msg = payload(resp)
    assert "result" not in msg or msg["result"].get("isError") is True
    assert msg.get("error", {}).get("code") in (-32020, -32602)


def test_rbac_operator_cancels_pending_order(orders_token):
    """S13: an operator sees every tool and cancels an order; PostgreSQL records who did it."""
    assert tool_names(orders_token) == READ_TOOLS | {"cancel_order"}
    order_id = int(
        psql(
            "INSERT INTO orders.items (customer, status, total_pence) "
            "VALUES ('e2e-customer', 'pending', 100) RETURNING id"
        ).splitlines()[0]
    )
    result = payload(
        rpc(orders_token, "tools/call", name="cancel_order", arguments={"order_id": order_id})
    )["result"]
    assert result["isError"] is False
    assert result["structuredContent"]["status"] == "cancelled"
    row = psql(f"SELECT status, cancelled_by FROM orders.items WHERE id = {order_id}")
    assert row == "cancelled|orders-agent"


def test_guardrail_bulk_export_blocked(orders_token):
    """S14: list_orders with limit > 50 is rejected by the gateway guardrail, even for operators."""
    resp = rpc(orders_token, "tools/call", name="list_orders", arguments={"limit": 500})
    assert resp.status_code == 200
    result = payload(resp)["result"]
    assert result["isError"] is True
    assert "bulk export blocked" in result["content"][0]["text"]
    # A string limit must not slip past the CEL comparison either
    resp = rpc(orders_token, "tools/call", name="list_orders", arguments={"limit": "500"})
    assert payload(resp)["result"]["isError"] is True
    ok = payload(rpc(orders_token, "tools/call", name="list_orders", arguments={"limit": 50}))
    assert ok["result"]["isError"] is False


# --- protocol negotiation -----------------------------------------------------------------------


def test_negotiation_sdk_auto_picks_2026(reporting_token):
    """S15: the SDK client probes server/discover through the gateway and settles on 2026-07-28."""
    version, tools = asyncio.run(list_tools(reporting_token, mode="auto"))
    assert (version, set(tools)) == (MODERN, READ_TOOLS)


def test_negotiation_legacy_handshake_still_enforced(reporting_token):
    """S16: a client forced to the 2025-11-25 handshake gets the same RBAC."""
    version, tools = asyncio.run(list_tools(reporting_token, mode="legacy"))
    assert (version, set(tools)) == ("2025-11-25", READ_TOOLS)


# --- agents in pods -----------------------------------------------------------------------------


def test_pod_agents_hold_only_vault_audience_token():
    """S17: agent pods mount only the aud=vault projected token, no API-server token, plus the JWT
    their Vault Agent sidecar renders."""
    out = kubectl("exec", "-n", "agents", "deploy/orders-agent", "--", "ls", "/var/run/secrets")
    assert out.stdout.split() == ["vault"]  # no kubernetes.io API token mounted
    out = kubectl("exec", "-n", "agents", "deploy/orders-agent", "--", "ls", "/vault/secrets")
    assert out.stdout.split() == ["jwt"]


def live_pod(agent: str) -> dict:
    """The agent's running pod that is not terminating (one may linger after a rollout)."""
    pods = json.loads(
        kubectl(
            "get", "pod", "-n", "agents", "-l", f"app.kubernetes.io/name={agent}", "-o", "json"
        ).stdout
    )["items"]
    live = [
        p
        for p in pods
        if "deletionTimestamp" not in p["metadata"] and p["status"].get("phase") == "Running"
    ]
    assert live, f"no running {agent} pod"
    return live[0]


def test_exchange_sidecar_jwt_in_pod():
    """S46: the Vault Agent sidecar keeps the pod's gateway JWT in /vault/secrets/jwt; the gateway
    accepts it and the pod's CLI uses it instead of exchanging its SA token itself."""
    pod = live_pod("reporting-agent")
    name = pod["metadata"]["name"]
    assert [c["name"] for c in pod["spec"]["containers"]] == ["agent", "vault-agent"]
    token = kubectl("exec", "-n", "agents", name, "-c", "agent", "--", "cat", "/vault/secrets/jwt")
    claims = decode_claims(token.stdout.strip())
    assert (claims["aud"], claims["agent"], claims["role"]) == (
        "mcp-gateway",
        "reporting-agent",
        "reader",
    )
    # Valid for 15 min, re-rendered every 10 (after about 9 with jitter). Less left means the sidecar
    # missed a render, e.g. right after the laptop slept; it catches up at its next timer.
    assert claims["exp"] - time.time() > 240, "sidecar JWT is stale"
    assert rpc(token.stdout.strip(), "server/discover").status_code == 200
    run = kubectl(
        "exec", "-n", "agents", name, "-c", "agent", "--", "agent-client", "call", "whoami"
    )
    out = json.loads(run.stdout.strip().splitlines()[-1])
    assert out["result"]["agent"] == "reporting-agent"
    for _ in range(5):  # the container runtime writes the log file asynchronously
        logs = kubectl("logs", "-n", "agents", name, "-c", "agent", "--tail=50").stdout
        events = [json.loads(ln) for ln in logs.splitlines() if out["session"] in ln]
        if events:
            break
        time.sleep(1)
    assert events[0]["event"] == "token_exchanged"
    assert events[0]["token_source"] == "file"


def test_pod_rbac_end_to_end():
    """S18: the same RBAC from inside the agent pods, each holding its SA token and sidecar JWT."""
    rc, out = agent_cli("reporting-agent", "list")
    assert (rc, out["protocol"], set(out["tools"])) == (0, MODERN, READ_TOOLS)
    rc, out = agent_cli("reporting-agent", "call", "cancel_order", "order_id=1")
    assert (rc, out["error"]) == (2, "unknown resource")
    rc, out = agent_cli("orders-agent", "call", "whoami")
    assert (rc, out["result"]["agent"], out["result"]["role"]) == (0, "orders-agent", "operator")
    # The pod's own log (kubectl logs) records the same run
    # By label: after a rollout, deploy/orders-agent may pick the old pod that is still terminating
    label = "app.kubernetes.io/name=orders-agent"
    for _ in range(5):  # the container runtime writes the log file asynchronously
        logs = kubectl("logs", "-n", "agents", "-l", label, "--tail=50").stdout
        events = [json.loads(ln) for ln in logs.splitlines() if out["session"] in ln]
        if len(events) == 2:
            break
        time.sleep(1)
    assert [e["event"] for e in events] == ["token_exchanged", "tool_called"]
    assert (events[0]["role"], events[1]["tool"]) == ("operator", "whoami")
    # the sidecar's JWT, not a fresh exchange
    assert events[0]["token_source"] == "file", "sidecar JWT stale or missing; see troubleshooting"


# --- bypass and audit ---------------------------------------------------------------------------

DIRECT = (
    "import urllib.request as u;"
    "r=u.Request('http://mcp-server.orders-mcp.svc.cluster.local:8000/mcp',data=b'{}',"
    "headers={'content-type':'application/json'});"
    "\ntry:\n u.urlopen(r,timeout=5)"
    "\nexcept Exception as e:"
    "\n c=getattr(e,'code',None)"
    "\n m=str(getattr(e,'reason',e))"
    "\n print(c or ('timeout' if 'timed out' in m else 'refused' if 'refused' in m else m))"
)


def probe_from_proxy_pod(code: str = DIRECT) -> str:
    """Run DIRECT in a throwaway pod labelled like the gateway in front of the server, in its namespace."""
    name = f"bypass-probe-{uuid.uuid4().hex[:6]}"
    ns = GATEWAY["ns"]
    try:
        kubectl(
            "run", name, "-n", ns, "--restart=Never",
            f"--labels=app.kubernetes.io/name={GATEWAY['label']}",
            "--image=localhost/mcp-agent:local", "--image-pull-policy=Never",
            "--", "python", "-c", code,
        )  # fmt: skip
        kubectl(
            "wait", "-n", ns, f"pod/{name}", "--for=jsonpath={.status.phase}=Succeeded",
            "--timeout=90s",
        )  # fmt: skip
        return kubectl("logs", "-n", ns, name).stdout.strip()
    finally:
        kubectl(
            "delete", "pod", "-n", ns, name, "--ignore-not-found", "--wait=false", check=False
        )  # fmt: skip


def test_bypass_without_jwt_401():
    """S19: even from the proxy's position, a request without a Vault JWT gets 401."""
    assert probe_from_proxy_pod() == "401"


def test_bypass_blocked_by_networkpolicy():
    """S20: from the agents namespace the connection is refused (k3s NetworkPolicy rejects it)."""
    out = kubectl("exec", "-n", "agents", "deploy/reporting-agent", "--", "python", "-c", DIRECT)
    assert out.stdout.strip() in ("refused", "timeout")
    # The Service itself is up: the same request from the proxy's position reaches the server
    assert probe_from_proxy_pod() == "401"


def _agent_calls() -> list[dict]:
    logs = kubectl("logs", "-n", GATEWAY["ns"], f"deploy/{GATEWAY['deploy']}", "--tail=500")
    entries = [json.loads(ln) for ln in logs.stdout.splitlines() if ln.startswith("{")]
    return [
        e
        for e in entries
        if e.get("mcp_method") == "tools/call"
        and e.get("agent") == "orders-agent"
        and e.get("mcp_tool") == "whoami"
    ]


def test_log_access_log_has_agent_identity(orders_token):
    """S21: the access log names the agent, its role, the tool and the protocol of a tools/call."""
    before = len(_agent_calls())  # counted, not timed: the cluster clock may differ from the laptop
    rpc(orders_token, "tools/call", **WHOAMI)
    deadline = time.time() + 30
    while time.time() < deadline:
        calls = _agent_calls()
        if len(calls) > before:
            last = calls[-1]
            assert (last["agent_role"], last["mcp_protocol"]) == ("operator", MODERN)
            return
        time.sleep(2)
    pytest.fail("no new access-log entry for the orders-agent tools/call")


# --- PostgreSQL dynamic credentials ------------------------------------------------------------


def server_db_user(token: str) -> str:
    result = payload(rpc(token, "tools/call", **WHOAMI))["result"]
    return result["structuredContent"]["database_user"]


def test_db_dynamic_user(orders_token):
    """S22: the server queries PostgreSQL as a Vault-created, expiring user."""
    user = server_db_user(orders_token)
    assert user.startswith("v-")
    assert psql(f"SELECT rolvaliduntil IS NOT NULL FROM pg_roles WHERE rolname = '{user}'") == "t"
    assert psql(f"SELECT pg_has_role('{user}', 'mcp_orders', 'member')") == "t"


def test_db_least_privilege(orders_token):
    """S23: the dynamic user can read orders and update status, nothing else."""
    user = server_db_user(orders_token)
    checks = {
        "has_table_privilege('{u}', 'orders.items', 'SELECT')": "t",
        "has_column_privilege('{u}', 'orders.items', 'status', 'UPDATE')": "t",
        "has_column_privilege('{u}', 'orders.items', 'total_pence', 'UPDATE')": "f",
        "has_table_privilege('{u}', 'orders.items', 'DELETE')": "f",
        "has_table_privilege('{u}', 'payments.card_tokens', 'SELECT')": "f",
    }
    for expr, want in checks.items():
        assert psql("SELECT " + expr.format(u=user)) == want, expr


ROTATED_CHECK = (
    "import sys, psycopg\n"
    "try:\n"
    "    psycopg.connect(host='postgres.postgres.svc.cluster.local', dbname='orders',\n"
    "                    user='vault_admin', password=sys.stdin.read(),\n"
    "                    connect_timeout=5).close()\n"
    "    print('login ok')\n"
    "except psycopg.OperationalError as e:\n"
    "    print(e)\n"
)


def test_db_root_password_rotated():
    """S24: Vault rotated vault_admin's bootstrap password, so the stored one no longer works.

    Checked over the network from the MCP server pod: inside the PostgreSQL pod, 127.0.0.1 is
    trusted without a password, so a local check would prove nothing.
    """
    secret = kubectl(
        "get",
        "secret",
        "postgres-credentials",
        "-n",
        "postgres",
        "-o",
        "jsonpath={.data.vault-admin-password}",
    ).stdout
    out = subprocess.run(
        [
            "kubectl",
            "exec",
            "-i",
            "-n",
            "orders-mcp",
            "deploy/mcp-server",
            "--",
            "python",
            "-c",
            ROTATED_CHECK,
        ],
        input=base64.b64decode(secret).decode(),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert "password authentication failed" in out.stdout
    # The superuser has no password at all after bootstrap: network logins as postgres fail too
    pg = kubectl(
        "get",
        "secret",
        "postgres-credentials",
        "-n",
        "postgres",
        "-o",
        "jsonpath={.data.postgres-password}",
    ).stdout
    out = subprocess.run(
        [
            "kubectl",
            "exec",
            "-i",
            "-n",
            "orders-mcp",
            "deploy/mcp-server",
            "--",
            "python",
            "-c",
            ROTATED_CHECK.replace("vault_admin", "postgres"),
        ],
        input=base64.b64decode(pg).decode(),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert "password authentication failed" in out.stdout


def test_db_revoke_recovers_with_new_user(orders_token):
    """S25: revoking the server's leases drops its user; the next tool call gets a new one."""
    before = server_db_user(orders_token)
    vault("lease", "revoke", "-sync", "-prefix", "database/creds/mcp-orders")
    assert psql(f"SELECT count(*) FROM pg_roles WHERE rolname = '{before}'") == "0"
    after = server_db_user(orders_token)
    assert after.startswith("v-") and after != before


# --- LLM route and the admin UI ----------------------------------------------------------------------

MESSAGE = {
    "model": "claude-haiku-5-5",
    "max_tokens": 64,
    "messages": [{"role": "user", "content": "Reply with the single word: pong"}],
}
SA_NS = GATEWAY["ns"]
BASE_URL = "http://localhost:13000"


def has_anthropic_key() -> bool:
    out = kubectl("get", "secret", "anthropic-api-key", "-n", SA_NS, check=False)
    return out.returncode == 0


needs_key = pytest.mark.skipif(
    not has_anthropic_key(), reason="no Secret anthropic-api-key (ANTHROPIC_API_KEY unset)"
)


def ui_login() -> tuple[str, str]:
    """AGW_UI_USER / AGW_UI_PASSWORD from the environment or the project's .env."""
    values = {k: os.environ[k] for k in ("AGW_UI_USER", "AGW_UI_PASSWORD") if os.environ.get(k)}
    env_file = Path(__file__).resolve().parents[3] / ".env"
    if env_file.is_file():
        for line in env_file.read_text().splitlines():
            key, _, value = line.removeprefix("export ").partition("=")
            value = value.strip().strip("'\"")  # same as dotenv: optional surrounding quotes
            if key in ("AGW_UI_USER", "AGW_UI_PASSWORD") and value:
                values.setdefault(key, value)
    return values.get("AGW_UI_USER", "admin"), values["AGW_UI_PASSWORD"]


@pytest.fixture(scope="module")
def gw():
    """agentgateway on the laptop (k3d port mapping): LLM, MCP and the UI share one base URL."""
    return {"llm": BASE_URL, "ui": BASE_URL}


def llm_post(base: str, token: str | None, body: dict | None = None) -> httpx.Response:
    headers = {"anthropic-version": "2023-06-01"}
    if token:
        headers["authorization"] = f"Bearer {token}"
    return httpx.post(f"{base}/v1/messages", json=body or MESSAGE, headers=headers, timeout=60)


def agent_cli_llm(agent: str, *prompt: str, session: str | None = None) -> tuple[int, dict]:
    """Run agent-llm inside the agent's pod (it holds its projected SA token and the sidecar-rendered JWT)."""
    env = ["env", f"AGENT_SESSION_ID={session}"] if session else []
    out = kubectl(
        "exec", "-n", "agents", f"deploy/{agent}", "--", *env, "agent-llm", "--agent", agent,
        *(prompt or ("Reply with the single word: pong",)), check=False, timeout=90,
    )  # fmt: skip
    return out.returncode, json.loads(out.stdout.strip().splitlines()[-1])


def test_llm_needs_credentials(gw):
    """S26: the LLM route needs a Vault JWT (no API keys): none or a bad one gets 401."""
    assert llm_post(gw["llm"], None).status_code == 401
    assert llm_post(gw["llm"], "not-a-jwt").status_code == 401


def test_llm_wrong_role_403(gw, reporting_token, orders_token):
    """S27: valid JWTs whose role is not llm (reader, operator) are refused by the gateway."""
    for token in (reporting_token, orders_token):
        resp = llm_post(gw["llm"], token)
        assert (resp.status_code, resp.text) == (403, "authorization failed")
    rc, out = agent_cli_llm("orders-agent")
    assert (rc, out["status"]) == (2, 403)


def test_llm_agent_has_no_mcp_tools(llm_token):
    """S28: role llm gets no MCP tools (laptop request and from its pod)."""
    assert tool_names(llm_token) == set()
    rc, out = agent_cli("llm-agent", "list")
    assert (rc, out["tools"]) == (0, [])


@needs_key
def test_llm_agent_pod_gets_haiku_reply(gw, llm_token):
    """S29: llm-agent gets a Haiku reply; any other model is refused (Haiku is the only model)."""
    rc, out = agent_cli_llm("llm-agent")
    assert (rc, out["model"], out["stop_reason"]) == (0, "claude-haiku-5-5", "end_turn")
    assert out["text"].strip()
    resp = llm_post(gw["llm"], llm_token, MESSAGE | {"model": "claude-opus-5-5"})
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "model_not_found"


def test_llm_key_never_reaches_agents():
    """S30: no agent pod has the Anthropic key, and no agent ServiceAccount may read its Secret."""
    check = "import os; print('ANTHROPIC_API_KEY' in os.environ)"
    for agent in ("llm-agent", "orders-agent", "reporting-agent"):
        out = kubectl("exec", "-n", "agents", f"deploy/{agent}", "--", "python", "-c", check)
        assert out.stdout.strip() == "False"
        can = kubectl(
            "auth", "can-i", "get", "secret/anthropic-api-key", "-n", SA_NS,
            f"--as=system:serviceaccount:agents:{agent}", check=False,
        )  # fmt: skip
        assert can.stdout.strip() == "no"


def _llm_calls(max_tokens: int) -> list[dict]:
    logs = kubectl("logs", "-n", SA_NS, f"deploy/{GATEWAY['deploy']}", "--tail=2000")
    entries = [json.loads(ln) for ln in logs.stdout.splitlines() if ln.startswith("{")]
    return [
        e
        for e in entries
        if e.get("agent") == "llm-agent" and e.get("gen_ai.request.max_tokens") == max_tokens
    ]


def test_llm_access_log_has_agent_and_model(gw, llm_token):
    """S31: the access log names the agent and role of an LLM call (with a key: model, tokens)."""
    # A max_tokens value no other test uses marks this request's log line (no clock comparison)
    marker = 100 + uuid.uuid4().int % 900
    resp = llm_post(gw["llm"], llm_token, MESSAGE | {"max_tokens": marker})
    assert resp.status_code == (200 if has_anthropic_key() else 401)
    deadline = time.time() + 30
    while time.time() < deadline:
        calls = _llm_calls(marker)
        if calls:
            last = calls[-1]
            assert (last["agent_role"], last["http.status"]) == ("llm", resp.status_code)
            assert last["gen_ai.request.model"] == "claude-haiku-5-5"
            if resp.status_code == 200:
                assert last["gen_ai.response.model"] == "claude-haiku-5-5"
                assert last["gen_ai.usage.output_tokens"] > 0
            return
        time.sleep(2)
    pytest.fail("no access-log entry for the llm-agent call")


def test_llm_only_messages_api_routed(gw, llm_token):
    """S32: other Anthropic endpoints are refused, so batches cannot ask for other models."""
    headers = {"authorization": f"Bearer {llm_token}", "anthropic-version": "2023-06-01"}
    for path in ("/v1/models", "/v1/messages/batches", "/v1/files"):
        resp = httpx.get(f"{gw['llm']}{path}", headers=headers, timeout=15)
        assert resp.status_code == 403, path


def session_cli(agent: str, session: str, *args: str) -> tuple[int, dict]:
    """agent-client in the agent's pod, with a known session id."""
    out = kubectl(
        "exec", "-n", "agents", f"deploy/{agent}", "--", "env", f"AGENT_SESSION_ID={session}",
        "agent-client", *args, check=False,
    )  # fmt: skip
    return out.returncode, json.loads(out.stdout.strip().splitlines()[-1])


def gateway_mcp_calls(session: str) -> list[dict]:
    """The gateway's access-log lines for one session (proves the calls went through it)."""
    logs = kubectl("logs", "-n", SA_NS, f"deploy/{GATEWAY['deploy']}", "--tail=2000")
    entries = [json.loads(ln) for ln in logs.stdout.splitlines() if ln.startswith("{")]
    return [e for e in entries if e.get("session") == session]


def test_gateway_logs_mcp_calls_with_policies():
    """S33: MCP calls show in the gateway's access log under their session, with RBAC and guardrail."""
    session = f"e2e-{uuid.uuid4().hex[:12]}"
    rc, out = session_cli("reporting-agent", session, "list")
    assert (rc, set(out["tools"])) == (0, READ_TOOLS)
    rc, out = session_cli("orders-agent", session, "list")
    assert (rc, set(out["tools"])) == (0, READ_TOOLS | {"cancel_order"})
    rc, out = session_cli("reporting-agent", session, "call", "cancel_order", "order_id=1")
    assert (rc, out["error"]) == (2, "unknown resource")
    rc, out = session_cli("orders-agent", session, "call", "list_orders", "limit=500")
    assert (rc, out["isError"]) == (1, True)
    assert "bulk export blocked" in out["text"]
    # Both calls were handled (and logged) by the gateway
    deadline = time.time() + 30
    tools: set[str] = set()
    while time.time() < deadline and tools != {"cancel_order", "list_orders"}:
        tools = {e.get("mcp_tool") for e in gateway_mcp_calls(session)} & {
            "cancel_order",
            "list_orders",
        }
        time.sleep(1)
    assert tools == {"cancel_order", "list_orders"}


def test_gateway_ui_login_and_models(gw):
    """S34: the admin UI needs its login, runs in standalone mode, read-only, and lists the Haiku model."""
    ui = gw["ui"]
    assert httpx.get(f"{ui}/ui/", timeout=10).status_code == 401
    assert httpx.get(f"{ui}/ui/", auth=("admin", "wrong"), timeout=10).status_code == 401
    auth = ui_login()
    runtime = httpx.get(f"{ui}/api/runtime", auth=auth, timeout=10).json()
    assert (runtime["ui"]["gatewayMode"], runtime["ui"]["configStoreMode"]) == (
        "standalone",
        "readOnly",
    )
    effective = httpx.get(f"{ui}/api/config/effective", auth=auth, timeout=10)
    assert effective.status_code == 200
    assert "claude-haiku-5-5" in effective.text


def test_gateway_analytics_by_agent_and_session(gw):
    """S35: an llm-agent run shows in the UI's analytics under its agent and session, with its prompt."""
    session = f"e2e-{uuid.uuid4().hex[:12]}"
    rc, out = agent_cli_llm("llm-agent", session=session)
    assert out["session"] == session
    auth = ui_login()
    body = {
        "filters": {"attributes": {"agentgateway.session": [session]}},
        "groupBy": [
            {"field": "attributes", "key": "agentgateway.user"},
            {"field": "attributes", "key": "agentgateway.group"},
            {"field": "responseModel"},
        ],
    }
    groups: list[dict] = []
    deadline = time.time() + 30
    while time.time() < deadline and not groups:
        resp = httpx.post(
            f"{gw['ui']}/api/logs/analytics/summary", json=body, auth=auth, timeout=15
        )
        assert resp.status_code == 200
        groups = resp.json()["groups"]
        time.sleep(1)
    assert len(groups) == 1, groups
    (group,) = groups
    assert group["group"]["agentgateway.user"] == "llm-agent"
    assert group["group"]["agentgateway.group"] == session
    if rc == 0:
        assert group["group"]["responseModel"] == "claude-haiku-5-5"
        assert group["cost"] > 0
    # frontendPolicies.accessLog.database.llm: full keeps the prompt for the Logs page
    logs = httpx.post(
        f"{gw['ui']}/api/logs/search",
        json={"filters": {"attributes": {"agentgateway.session": [session]}}},
        auth=auth, timeout=15,
    ).json()["logs"]  # fmt: skip
    assert logs and "pong" in (logs[0]["promptPreview"] or "")


LOADBALANCER = "k3d-agw-mcp-auth-serverlb"
GATEWAY_SVC = f"agentgateway.{SA_NS}.svc.cluster.local:13000"


def pod_get(agent: str, path: str, password: str | None = None, host: str = GATEWAY_SVC) -> str:
    """HTTP status of a GET from inside an agent pod to the gateway (password on stdin)."""
    code = (
        "import sys,base64,urllib.request as u\n"
        "pw=sys.stdin.read(); h={}\n"
        "if pw: h['Authorization']='Basic '+base64.b64encode(('admin:'+pw).encode()).decode()\n"
        "try: print(u.urlopen(u.Request(sys.argv[1],headers=h),timeout=10).status)\n"
        "except Exception as e: print(getattr(e,'code',None) or 'error')"
    )
    out = subprocess.run(
        ["kubectl", "exec", "-i", "-n", "agents", f"deploy/{agent}", "--", "python", "-c", code,
         f"http://{host}{path}"],
        input=password or "", capture_output=True, text=True, check=False, timeout=60,
    )  # fmt: skip
    return out.stdout.strip()


def test_gateway_one_port_keeps_ui_and_traffic_apart(llm_token):
    """S36: one port, separate auth: the UI only answers the laptop, a JWT does not open it, the UI
    login does not open LLM or MCP, and the admin API (/config_dump) is not reachable."""
    auth = ui_login()
    # A Vault JWT is not a UI login; a UI login is not a Vault JWT
    jwt = {"authorization": f"Bearer {llm_token}"}
    assert httpx.get(f"{BASE_URL}/api/runtime", headers=jwt, timeout=10).status_code == 401
    assert (
        httpx.post(f"{BASE_URL}/v1/messages", json=MESSAGE, auth=auth, timeout=10).status_code
        == 401
    )
    basic = "Basic " + base64.b64encode(f"{auth[0]}:{auth[1]}".encode()).decode()
    assert rpc(None, "server/discover", headers={"authorization": basic}).status_code == 401
    # The admin endpoints stay on the pod's loopback: on 13000 they fall to the LLM route (JWT required)
    assert httpx.get(f"{BASE_URL}/config_dump", auth=auth, timeout=10).status_code == 401
    # From an agent pod the UI refuses even the right password (source is not the laptop)
    assert pod_get("reporting-agent", "/api/runtime", auth[1]) == "403"
    assert pod_get("reporting-agent", "/ui/") == "401"
    # Nor through the NodePort (node bridge, node address): the source stays the pod address
    node = kubectl(
        "get", "nodes", "-o", "jsonpath={.items[0].status.addresses[?(@.type=='InternalIP')].address}"
    ).stdout  # fmt: skip
    for host in ("10.42.0.1:30300", f"{node}:30300"):
        assert pod_get("reporting-agent", "/api/runtime", auth[1], host) == "403", host
    # Nor through k3d's load balancer or the host port, which the agents' egress policy cuts off
    for host in (f"{LOADBALANCER}:30300", "host.k3d.internal:13000"):
        assert pod_get("reporting-agent", "/api/runtime", auth[1], host) == "error", host


# --- one endpoint per MCP server: /orders/mcp, /mcp (Playground copy), /terraform/mcp ----------

TF_TOOLS = {
    "get_latest_module_version", "get_latest_provider_version", "get_module_details",
    "get_policy_details", "get_provider_capabilities", "get_provider_details", "search_modules",
    "search_policies", "search_provider_docs",
}  # fmt: skip
TF_READER_TOOLS = {
    "get_latest_provider_version",
    "get_provider_capabilities",
    "search_provider_docs",
}
VAULT_PROVIDER = {"namespace": "hashicorp", "name": "vault"}


def tools_on(token: str, server: str) -> tuple[str, set[str]]:
    version, names = asyncio.run(list_tools(token, url=gateway_url(server)))
    return version, set(names)


def call_on(token: str, server: str, name: str, arguments: dict):
    """Call a tool on one endpoint; a refused tool comes back as the MCPError's message."""
    try:
        return asyncio.run(call_tool(token, name, arguments, url=gateway_url(server)))
    except MCPError as err:
        return str(err)


def text_of(result) -> str:
    return " ".join(getattr(c, "text", "") for c in result.content)


def test_endpoint_playground_matches_orders(reporting_token, orders_token):
    """S37: /mcp (the UI's MCP Playground) gives the same tools, refusals and guardrail as /orders/mcp."""
    for token in (reporting_token, orders_token):
        assert tools_on(token, "playground") == tools_on(token, "orders")
    for server in ("orders", "playground"):
        assert (
            call_on(reporting_token, server, "cancel_order", {"order_id": 1}) == "unknown resource"
        )
        blocked = call_on(orders_token, server, "list_orders", {"limit": 500})
        assert blocked.is_error and "bulk export blocked" in text_of(blocked)


def test_terraform_infra_sees_registry_tools(infra_token):
    """S38: infra-agent gets every public-registry tool on /terraform/mcp, with unprefixed names."""
    assert tools_on(infra_token, "terraform")[1] == TF_TOOLS


def test_terraform_registry_call(infra_token):
    """S39: a real registry lookup through the gateway (the lab needs internet from the cluster)."""
    result = call_on(infra_token, "terraform", "get_latest_provider_version", VAULT_PROVIDER)
    assert not isinstance(result, str), result
    text = text_of(result)
    assert not result.is_error, (
        f"{text} (internet egress from the cluster to registry.terraform.io?)"
    )
    assert text.strip()[0].isdigit(), text  # a version such as 5.14.0


def test_terraform_reader_gets_three_lookups(reporting_token):
    """S40: reporting-agent sees only three namespace lookups; other tools are hidden and refused."""
    assert tools_on(reporting_token, "terraform")[1] == TF_READER_TOOLS
    assert call_on(reporting_token, "terraform", "search_modules", {"module_query": "vpc"}) == (
        "unknown resource"
    )


def test_terraform_endpoints_are_isolated(infra_token, orders_token, llm_token):
    """S41: each endpoint serves only its server's tools; operator and llm get no Terraform tools."""
    for token in (orders_token, llm_token):
        assert tools_on(token, "terraform")[1] == set()
    assert tools_on(infra_token, "orders")[1] == set()
    assert tools_on(infra_token, "playground")[1] == set()
    assert call_on(infra_token, "orders", "list_orders", {}) == "unknown resource"
    assert call_on(orders_token, "terraform", "search_modules", {"module_query": "vpc"}) == (
        "unknown resource"
    )


def test_terraform_guardrail_official_providers_only(infra_token):
    """S42: a provider namespace other than hashicorp is rejected by the gateway's guardrail."""
    for name, arguments in (
        ("get_latest_provider_version", {"namespace": "someone-else", "name": "vault"}),
        ("search_provider_docs", {
            "provider_name": "vault", "provider_namespace": "someone-else",
            "service_slug": "kv", "provider_document_type": "resources",
        }),
    ):  # fmt: skip
        result = call_on(infra_token, "terraform", name, arguments)
        assert result.is_error and "only official providers" in text_of(result), name


# A plain HTTP server that prints each request's header names, run in place of the Terraform server
HEADER_ECHO = (
    "import http.server as h,json,sys\n"
    "class E(h.BaseHTTPRequestHandler):\n"
    " def do_POST(s):\n"
    "  s.rfile.read(int(s.headers.get('content-length') or 0))\n"
    "  print(json.dumps(sorted(k.lower() for k in s.headers.keys())),flush=True)\n"
    "  s.send_response(500);s.end_headers()\n"
    " do_GET=do_POST\n"
    "h.HTTPServer(('0.0.0.0',8080),E).serve_forever()"
)


def test_terraform_no_credential_upstream(infra_token):
    """S43: no JWT gets 401 on all three endpoints; with a JWT, neither it nor a TFE token header or
    an Origin reaches the Terraform server (a header echo stands in for it during the test)."""
    for server in ("orders", "playground", "terraform"):
        assert rpc(None, "server/discover", server=server).status_code == 401, server
    ns, name = "terraform-mcp", f"header-echo-{uuid.uuid4().hex[:6]}"
    label = "app.kubernetes.io/name=terraform-mcp"
    kubectl("scale", "deploy/terraform-mcp", "-n", ns, "--replicas=0")
    try:
        # The Service then selects only the echo, which carries the server's label
        kubectl("wait", "-n", ns, "--for=delete", "pod", "-l", label, "--timeout=90s", check=False)
        kubectl(
            "run", name, "-n", ns, "--restart=Never", f"--labels={label}",
            "--image=localhost/mcp-agent:local", "--image-pull-policy=Never",
            "--", "python", "-c", HEADER_ECHO,
        )  # fmt: skip
        kubectl("wait", "-n", ns, f"pod/{name}", "--for=condition=Ready", "--timeout=90s")
        headers = {
            "tfe_token": "fake",
            "tfe_address": "https://evil.example",
            "tfe_skip_tls_verify": "true",
            "origin": "http://x",
            SESSION_HEADER: "e2e-header-echo",  # positive control: client headers do reach upstream
        }
        deadline, seen = time.time() + 30, []
        while time.time() < deadline and not seen:
            # Repeated: the echo may not listen yet when its pod turns Ready
            with contextlib.suppress(httpx.HTTPError):
                rpc(infra_token, "server/discover", headers=headers, server="terraform")
            lines = kubectl("logs", "-n", ns, name).stdout.splitlines()
            seen = [json.loads(ln) for ln in lines if ln.startswith("[")]
            time.sleep(1)
        assert seen, "the gateway sent nothing upstream"
        stripped = {"authorization", "tfe_token", "tfe_address", "tfe_skip_tls_verify", "origin"}
        for names in seen:
            assert SESSION_HEADER in names, names
            assert not stripped & set(names), names
    finally:
        # --now: python as PID 1 ignores SIGTERM, and a terminating echo would still get requests
        kubectl("delete", "pod", "-n", ns, name, "--ignore-not-found", "--now", check=False)
        kubectl("scale", "deploy/terraform-mcp", "-n", ns, "--replicas=1")
        kubectl("rollout", "status", "deploy/terraform-mcp", "-n", ns, "--timeout=90s", check=False)
        # Back in service through the gateway before the next scenario (task deploy:terraform-mcp
        # restores it if this run was interrupted)
        deadline, back = time.time() + 60, False
        while time.time() < deadline and not back:
            with contextlib.suppress(Exception):  # still starting
                back = tools_on(infra_token, "terraform")[1] == TF_TOOLS
            time.sleep(0 if back else 2)
        assert back, "terraform-mcp did not come back after the header echo"


DIRECT_TF = DIRECT.replace(
    "u.Request('http://mcp-server.orders-mcp.svc.cluster.local:8000/mcp',data=b'{}',"
    "headers={'content-type':'application/json'})",
    "u.Request('http://terraform-mcp.terraform-mcp.svc.cluster.local:8080/health')",
).replace("u.urlopen(r,timeout=5)", "print(u.urlopen(r,timeout=5).status)")


def test_terraform_bypass_blocked_by_networkpolicy():
    """S44: agent pods cannot reach the Terraform server around the gateway; from the gateway's
    position the same request reaches it (so the refusal is the NetworkPolicy, not a down server)."""
    assert DIRECT_TF != DIRECT
    out = kubectl("exec", "-n", "agents", "deploy/reporting-agent", "--", "python", "-c", DIRECT_TF)
    assert out.stdout.strip() in ("refused", "timeout")
    assert probe_from_proxy_pod(DIRECT_TF) == "200"


def test_terraform_protocol_negotiated(infra_token, reporting_token):
    """S45: the client's version per endpoint: 2026-07-28 for orders; the Terraform server (pinned
    1.4.1) only speaks 2025-11-25, which the gateway negotiates for /terraform/mcp."""
    assert tools_on(reporting_token, "orders")[0] == MODERN
    assert tools_on(infra_token, "terraform")[0] == "2025-11-25"
