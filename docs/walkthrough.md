# Walkthrough: agentgateway, Vault JWTs and dynamic PostgreSQL credentials

Two agent pods call an orders MCP server through agentgateway, and a third calls Claude Haiku through the same
gateway. Neither the agents nor the server hold a static secret: each pod proves who it is with its projected
Kubernetes ServiceAccount token, and Vault turns that into something short-lived. Agents get a 5-minute JWT for the
gateway; the server gets a 10-minute PostgreSQL user. The one static secret, the Anthropic API key, stays in the
gateway (see [The LLM route](#the-llm-route)).

![Token flow](images/token-flow.png)

## Build the lab

```bash
task init          # pre-commit hooks, Helm repo, .env, both uv projects
# optional, for live LLM calls: set ANTHROPIC_API_KEY=sk-ant-... in .env
task all           # every step below, then verify
```

A fresh run takes about 6 minutes. `task all` stops at the first failing step. Re-running it is safe.

| Step | Task | Result |
| --- | --- | --- |
| Cluster | `cluster:up` | k3d `agw-mcp-auth`; host ports 8200 (Vault), 13000 (gateway MCP) and 15000 (admin UI) |
| Vault | `install` (= `install:vault`, `init:vault`, `unseal:vault`, `config:vault`) | Vault CE 2.2.1, single-node Raft, unsealed, audit to stdout |
| Identity | `config:oidc` | `auth/kubernetes`, one role and entity per agent, OIDC key `agents`, roles `mcp-gateway`, `mcp-gateway-short`, `other-service` |
| Database | `install:postgres`, `config:db-secret` | Database `orders`, connection `orders` (root rotated), role `mcp-orders`, Kubernetes auth role `mcp-server` |
| Gateway | `install:gateway-api`, `install:agentgateway` | Gateway API CRDs v1.6.3, agentgateway v1.7.0 controller |
| Server | `deploy:mcp-server` | Images built and imported; `mcp/mcp-server` with its own ServiceAccount |
| Policies | `deploy:gateway` | Gateway, JWT and access-log policies, MCP backend, route, RBAC, guardrail and passthrough; Anthropic backend, route and policies with the key Secret (`config:anthropic`); admin UI gateway and its login (`ui:password`) |
| Agents | `deploy:agents`, `verify` | `agents/orders-agent`, `agents/reporting-agent` and `agents/llm-agent` pods |

## The identities

| Identity | ServiceAccount | Vault login | Gets |
| --- | --- | --- | --- |
| `orders-agent` | `agents/orders-agent` | `auth/kubernetes/role/orders-agent` | JWT with `role: operator` |
| `reporting-agent` | `agents/reporting-agent` | `auth/kubernetes/role/reporting-agent` | JWT with `role: reader` |
| `llm-agent` | `agents/llm-agent` | `auth/kubernetes/role/llm-agent` | JWT with `role: llm` (LLM route only, no MCP tools) |
| orders MCP server | `mcp/mcp-server` | `auth/kubernetes/role/mcp-server` | `database/creds/mcp-orders`: a `v-…` user in group `mcp_orders` |

The role claim comes from the Vault entity's metadata (`vault/agents.txt`), not from anything on the
ServiceAccount, so editing Kubernetes objects cannot escalate an agent. Every pod sets
`automountServiceAccountToken: false` and mounts only a projected token with `audience: vault`.

The JWT claims template:

```json
{"agent": {{identity.entity.name}}, "role": {{identity.entity.metadata.role}},
 "k8s_namespace": {{identity.entity.aliases.<k8s-accessor>.metadata.service_account_namespace}}}
```

## The gateway policies

![Gateway policies](images/policy-chain.png)

| Resource | File | Does |
| --- | --- | --- |
| `AgentgatewayPolicy jwt-vault` | `k8s/gateway/policy-jwt.yaml` | Strict JWT auth: issuer and audience pinned, JWKS from Vault in-cluster |
| `AgentgatewayPolicy accesslog-agent` | `k8s/gateway/policy-accesslog.yaml` | Adds `agent`, `agent_role`, `mcp_method`, `mcp_tool`, `mcp_protocol` to the access log |
| `AgentgatewayPolicy orders-mcp` | `k8s/mcp-server/policy-backend.yaml` | Tool RBAC, bulk-export guardrail, JWT passthrough to the server |
| `AgentgatewayPolicy anthropic-rbac`, `anthropic-backend` | `k8s/llm/policy.yaml` | LLM route only for `role: llm`; Anthropic key from a Secret; `/v1/messages` handled as Messages traffic |
| `AgentgatewayParameters agentgateway-proxy` | `k8s/gateway/parameters.yaml` | NodePorts, JSON logs, and the admin UI on its own gateway (`rawConfig`: `ui.gateways`, `ui.policies.basicAuth`) |
| `NetworkPolicy` | `k8s/mcp-server/networkpolicy.yaml`, `vault/postgres/postgres.yaml` | Only the proxy reaches the server; only the server and Vault reach PostgreSQL |

The RBAC rule is one CEL expression, because the entries in `matchExpressions` are ANDed:

```cel
(mcp.tool.name in ["list_orders", "get_order", "whoami"] && jwt.role in ["operator", "reader"]) ||
(mcp.tool.name == "cancel_order" && jwt.role == "operator")
```

## The LLM route

![LLM route](images/llm-flow.png)

`llm-agent` calls Claude Haiku at `/anthropic` on the same gateway listener as `/mcp`, so the same `jwt-vault`
policy checks its Vault JWT. On top of that, `anthropic-rbac` lets only `role: llm` through: orders-agent and
reporting-agent get `403 authorization failed`. The gateway then drops the agent's `Authorization` header, adds
the API key as `x-api-key` and sends the request to api.anthropic.com. The backend (`k8s/llm/backend.yaml`) pins
the model to `claude-haiku-5-5`, whatever model the caller asks for.

| Piece | Where |
| --- | --- |
| API key | `ANTHROPIC_API_KEY` in `.env`; `task config:anthropic` copies it (on stdin) into the Secret `agentgateway-system/anthropic-api-key`. Re-run it after changing the key |
| Who can read the key | Only the gateway: agent pods have no API-server token, no RBAC on the Secret and no key in their environment |
| Client | `agent-llm` (`client/src/agent_client/llm.py`): the Anthropic Python SDK with `base_url` set to the gateway and the Vault JWT as `auth_token` |

```bash
task llm                                   # llm-agent pod: a Haiku reply with model and token usage
task llm -- 'Name three Vault auth methods.'
LLM_AGENT=orders-agent task llm            # 403: role operator may not use the LLM route
```

Only `/anthropic/v1/messages` and `/anthropic/v1/messages/count_tokens` are routed. Every other Anthropic
endpoint (models, batches, files) gets 404, so an llm JWT cannot use batches to get around the model pin.

Without a key the route still deploys and the gateway checks work. `task config:anthropic` then deletes the
Secret, and live calls get `401 x-api-key header is required` from Anthropic. The access log records `agent`, `agent_role`, `gen_ai.request.model`,
`gen_ai.response.model` and `gen_ai.usage.*` for each LLM call.

The admin UI's **LLM → Models** page stays empty, and the Chat Playground is not offered. In controller mode
the UI only shows `AgentgatewayModel` resources there, and this lab uses an `AgentgatewayBackend` behind an
HTTPRoute. The route is listed under **Traffic → Routes** (`agentgateway-system/anthropic`).

## The database

![Dynamic database credentials](images/dynamic-db.png)

`mcp_orders` may `SELECT` `orders.items` and `UPDATE` only its `status` and `cancelled_by` columns. It has no grant
on `payments.card_tokens`, which sits in the same database. `cancel_order` records the calling agent (from the
verified JWT) in `cancelled_by`. `task db:users` lists the `v-…` users Vault has created.

## MCP 2026-07-28 on the wire

The SDK client sends `server/discover` first, then self-contained requests with no `initialize` and no
`Mcp-Session-Id`:

```http
POST /mcp
Authorization: Bearer <vault-jwt>
MCP-Protocol-Version: 2026-07-28
Mcp-Method: tools/call
Mcp-Name: cancel_order

{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"cancel_order","arguments":{"order_id":3},
 "_meta":{"io.modelcontextprotocol/protocolVersion":"2026-07-28", ...}}}
```

A client pinned to the 2025-11-25 handshake still works, under the same policies.

## Watching the demo

- Admin UI: `task ui` opens http://localhost:15000/ui/ and copies the password to the clipboard (`pbcopy`); sign
  in as `admin`. The password is `AGW_UI_PASSWORD` in `.env` (`task ui:password` generates it if empty and restarts
  the proxy; the cluster stores only an apr1 hash, which reaches the proxy as an env var from a Secret).
  The UI is exposed on its own gateway, as agentgateway intends (`ui.gateways` and `ui.policies` in the proxy's
  `rawConfig`): k3d maps host port 15000 to NodePort 31500 on that gateway, so no `kubectl port-forward` is
  needed. The UI gateway serves only the UI and its API; `/config_dump`, `/logging` and `/quitquitquit` stay on
  the admin address, 127.0.0.1:15000 inside the pod.
- Gateway: `task logs:gateway` prints one JSON line per request with `agent`, `agent_role`, `mcp_method`,
  `mcp_tool` and `mcp_protocol`, and for LLM calls the `gen_ai.*` model and token fields.
- Server: `task logs` shows `authorised agent=… role=…`, `creds_acquired user=v-…` and `db_login_failed`.
- Vault: `task logs:vault` shows every Kubernetes login, token mint and database lease.
- Database: `task db:users`.
- Live gateway config (what the controller pushed over xDS): `task config:dump` prints a summary;
  `task config:dump -- routes` (or `listeners`, `policies`, `backends`, `models`, `all`, or any jq filter) shows
  the detail. It port-forwards to the proxy's loopback admin port for the one request and saves
  `.tmp/config-dump.json`.

Run the agents yourself:

```bash
task token AGENT=orders-agent                                  # exchange an SA token, print the claims
task agent AGENT=reporting-agent -- list                       # inside the pod: the three read tools
task agent AGENT=reporting-agent -- call cancel_order order_id=3   # unknown resource
task agent AGENT=orders-agent -- call cancel_order order_id=3      # cancelled, cancelled_by orders-agent
task agent AGENT=orders-agent -- call whoami                   # agent, role and the v-… database user
```

## Scenarios

| # | Task | Shows |
| --- | --- | --- |
| 1, 3, 4 | `task demo:auth` | `401` without a token, with `aud=other-service`, or with a forged `role` claim |
| 2, 6, 7 | `task demo:exchange` | The JWT carries `agent`, `role` and `k8s_namespace`; another agent's SA token or an API-server-audience token is refused by Vault |
| 5 | `task demo:expiry` | A 5 s token is refused once `exp` plus the gateway's 60 s clock skew has passed (about 1 min) |
| 8 | `task demo:revoke` | A deleted pod's SA token can no longer log in to Vault |
| 9-13, 17, 18 | `task demo:rbac` | Readers see three tools; `cancel_order` gives HTTP 400 / `-32602`; a spoofed `Mcp-Name` header is not executed; operators cancel and PostgreSQL records who; the same from inside the pods, which hold only the Vault-audience token |
| 14 | `task demo:guardrail` | `list_orders` with `limit` over 50 returns `isError: true` for every role |
| 15, 16 | `task demo:protocol` | The SDK settles on 2026-07-28; a legacy handshake client gets the same RBAC |
| 19, 20 | `task demo:bypass` | Calling the server directly: `401` without a JWT, refused by NetworkPolicy from the agents namespace |
| 21 | `task demo:audit` | The access-log line names agent, role, tool and protocol |
| 22-24 | `task demo:db` | The server's user is a Vault `v-…` user with an expiry, can only read orders and update status, and Vault has rotated the bootstrap admin password |
| 25 | `task demo:db-revoke` | Revoking the server's leases drops its user; the next tool call gets a new one |
| 26, 27 | `task demo:ui` | The admin UI needs the htpasswd login; the UI gateway serves no admin API (`/config_dump`, `POST /logging`: 404) |
| 28-34 | `task demo:llm` | The LLM route: `401` without a JWT, `403` for reader and operator, no MCP tools for `role: llm`, a Haiku reply with the model pinned (skipped without a key), no key in any agent pod, the access log names agent, model and tokens, and other Anthropic endpoints (models, batches, files) get `404` |

`task test:e2e` runs all 34 (about 2 minutes); add `-- -m "not slow"` to skip scenario 5. `task test:all` adds the
unit tests and `verify`.

## After a laptop restart

```bash
task cluster:up && task unseal:vault && task verify
```

Vault keeps its data on the Raft volume. It always starts sealed; agents and the server cannot get credentials until
it is unsealed.

## Tear down

```bash
task clean   # deletes the cluster, vault-init.json and .env with the UI password (asks first)
```
