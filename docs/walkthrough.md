# Walkthrough: agentgateway, Vault JWTs and dynamic PostgreSQL credentials

Two agent pods call an orders MCP server through agentgateway, and a third calls Claude Haiku. By default one
agentgateway runs, in standalone mode (its own config file, LLM and MCP), whose full admin UI shows models, costs,
sessions and the playgrounds. `CONTROLLER=true` adds a second one managed by the Kubernetes controller (Gateway API
resources, MCP on localhost:13000), so both modes run side by side. Neither
the agents nor the server hold a static secret: each pod proves who it is with its projected Kubernetes
ServiceAccount token, and Vault turns that into something short-lived. Agents get a 5-minute JWT for the gateways;
the server gets a 10-minute PostgreSQL user. The Anthropic API key stays in the standalone gateway (see
[The standalone gateway and its UI](#the-standalone-gateway-and-its-ui)).

![Token flow](images/token-flow.png)

## Build the lab

```bash
task init          # pre-commit hooks, Helm repo, .env, both uv projects
# optional, for live LLM calls: set ANTHROPIC_API_KEY=sk-ant-... in .env
task all           # every step below, then verify
CONTROLLER=true task all   # also the controller-managed gateway (or set CONTROLLER=true in .env)
```

A fresh run takes about 6 minutes. `task all` stops at the first failing step. Re-running it is safe.

| Step | Task | Result |
| --- | --- | --- |
| Cluster | `cluster:up` | k3d `agw-mcp-auth`; host ports 8200 (Vault), 13000 (controller gateway, MCP), 14000 (standalone gateway, LLM and MCP) and 16006 (standalone UI) |
| Vault | `install` (= `install:vault`, `init:vault`, `unseal:vault`, `config:vault`) | Vault CE 2.2.1, single-node Raft, unsealed, audit to stdout |
| Identity | `config:oidc` | `auth/kubernetes`, one role and entity per agent, OIDC key `agents`, roles `mcp-gateway`, `mcp-gateway-short`, `other-service` |
| Database | `install:postgres`, `config:db-secret` | Database `orders`, connection `orders` (root rotated), role `mcp-orders`, Kubernetes auth role `mcp-server` |
| Gateway (`CONTROLLER=true` only) | `install:gateway-api`, `install:agentgateway` | Gateway API CRDs v1.6.3, agentgateway v1.7.0 controller |
| Server | `deploy:mcp-server` | Images built and imported; `mcp/mcp-server` with its own ServiceAccount |
| Policies (`CONTROLLER=true` only) | `deploy:gateway` | Gateway, JWT and access-log policies, MCP backend, route, RBAC, guardrail and passthrough |
| Standalone | `deploy:standalone` | `agentgateway/agentgateway` from `k8s/standalone/`: LLM and MCP on 14000, the UI login (`ui:password`) and the Anthropic key Secret (`config:anthropic`) |
| Agents | `deploy:agents`, `verify` | `agents/orders-agent`, `agents/reporting-agent` and `agents/llm-agent` pods |

## The identities

| Identity | ServiceAccount | Vault login | Gets |
| --- | --- | --- | --- |
| `orders-agent` | `agents/orders-agent` | `auth/kubernetes/role/orders-agent` | JWT with `role: operator` |
| `reporting-agent` | `agents/reporting-agent` | `auth/kubernetes/role/reporting-agent` | JWT with `role: reader` |
| `llm-agent` | `agents/llm-agent` | `auth/kubernetes/role/llm-agent` | JWT with `role: llm` (LLM only, no MCP tools) |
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
| `AgentgatewayParameters agentgateway-proxy` | `k8s/gateway/parameters.yaml` | NodePort 30300 and JSON logs |
| `NetworkPolicy` | `k8s/mcp-server/networkpolicy.yaml`, `k8s/standalone/networkpolicy.yaml`, `vault/postgres/postgres.yaml` | Only the two agentgateways reach the server; the standalone gateway accepts only its two Service ports; only the server and Vault reach PostgreSQL |

The RBAC rule is one CEL expression, because the entries in `matchExpressions` are ANDed:

```cel
(mcp.tool.name in ["list_orders", "get_order", "whoami"] && jwt.role in ["operator", "reader"]) ||
(mcp.tool.name == "cancel_order" && jwt.role == "operator")
```

## The standalone gateway and its UI

![LLM call through the standalone gateway](images/llm-flow.png)

A second agentgateway runs in **standalone mode**: configured by its own file (`k8s/standalone/config.yaml`, a
ConfigMap) instead of by the Kubernetes controller, in namespace `agentgateway`. That is what unlocks its full admin
UI. It carries both traffic types on port 14000 (`agentgateway.agentgateway.svc.cluster.local`):

| Traffic | Who | Rules |
| --- | --- | --- |
| LLM (`/v1/messages`, `/v1/messages/count_tokens`, `/v1/chat/completions`) | `llm-agent` (`agent-llm`) | Vault JWT with `role: llm` (no API keys). `claude-haiku-5-5` is the only model (others get `404 model_not_found`). Other paths, and other roles, get `403` |
| MCP (`/mcp`) | `agent-client` (default without the controller; `--gateway standalone` otherwise) | Vault JWT only, with the same tool RBAC, bulk-export guardrail and JWT passthrough as the controller gateway |

The Anthropic key goes from `ANTHROPIC_API_KEY` in `.env` into the Secret `agentgateway/anthropic-api-key`
(`task config:anthropic`, on stdin) and reaches only the gateway, as an env var read at start-up. Without a key the
gateway still runs, and live calls get `401` from Anthropic.

```bash
task llm                                   # llm-agent pod: a Haiku reply with model, tokens and session
task llm -- 'Name three Vault auth methods.'
LLM_AGENT=orders-agent task llm            # 403: role operator may not use the LLM route
task agent AGENT=orders-agent -- --gateway standalone list   # MCP through the standalone gateway
```

### The admin UI

`task ui` opens http://localhost:16006/ui/ and copies the password (`AGW_UI_PASSWORD` in `.env`, user `admin`) to
the clipboard, then exits: k3d maps the UI gateway (basic auth) to localhost:16006 and the LLM/MCP port the
Playgrounds call to localhost:14000, both bound to 127.0.0.1.

| Page | Shows |
| --- | --- |
| LLM → Models, Providers | `claude-haiku-5-5`, the only model; the Anthropic provider |
| LLM → Analytics | Tokens, cost or requests over time, grouped by model, **User** (the agent) or **Group** (the agent session, `x-agent-session-id`) |
| LLM → Logs | Every LLM call with prompt, response, tokens, cost and duration (`frontendPolicies.accessLog.database.llm: full`) |
| LLM → Costs | The model prices: the `anthropic` part of agentgateway's v1.7.0 catalog, shipped as `k8s/standalone/catalog/model-catalog.json` and listed in `config.modelCatalog`; costs in Analytics and Logs use it |
| LLM → Chat Playground | Chat with Haiku; paste `task token AGENT=llm-agent` as the Bearer token |
| MCP → Servers, Playground | The orders server; list and call tools with `task token AGENT=orders-agent` as the Bearer token |

Things to know about the UI:
- **Read-only.** `config.storage.mode: readOnly`: the UI shows the config but cannot change it (edits get
  `403 UI is configured as read-only`). The file is the only source, so Haiku stays the only model and the JWT
  and RBAC policies cannot be changed from the UI.
- **No Virtual API Keys.** The page is shown but keys are not enabled; the gateway accepts Vault JWTs only.
- **Spend from the UI.** The Chat Playground uses the gateway's Anthropic key. The UI is reachable only from this
  laptop (and the NetworkPolicy keeps pods away from its port).
- **Request log.** The SQLite database on the PVC holds LLM requests only; MCP calls are in `task logs:standalone`.
- **Costs → Refresh base costs** downloads a newer catalog from GitHub and cannot write a read-only config. To change
  prices, edit `k8s/standalone/catalog/model-catalog.json` (see its README) and run `task deploy:standalone`.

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

- Gateway: `task logs:gateway` prints one JSON line per request with `agent`, `agent_role`, `mcp_method`,
  `mcp_tool` and `mcp_protocol`, and for LLM calls the `gen_ai.*` model and token fields.
- Server: `task logs` shows `authorised agent=… role=…`, `creds_acquired user=v-…` and `db_login_failed`.
- Vault: `task logs:vault` shows every Kubernetes login, token mint and database lease.
- Database: `task db:users`.
- Live gateway config (what the controller pushed over xDS): `task config:dump` prints a summary;
  `task config:dump -- routes` (or `listeners`, `policies`, `backends`, `models`, `all`, or any jq filter) shows
  the detail. It port-forwards to the proxy's loopback admin port for the one request and saves
  `.tmp/config-dump.json`. The controller gateway's own admin UI is not exposed: in controller (xDS) mode it is a
  read-only view of this config.
- Standalone gateway: `task ui` (models, costs, sessions, logs, playgrounds) and `task logs:standalone`.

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
| 26-32 | `task demo:llm` | The standalone gateway's LLM route: `401` without or with a bad JWT, `403` for reader and operator, no MCP tools for `role: llm` on either gateway, a Haiku reply and `404` for any other model (skipped without a key), no key in any agent pod, the access log names agent, model and tokens, other Anthropic endpoints (models, batches, files) get `403` |
| 33-35 | `task demo:standalone` | MCP through the standalone gateway has the same RBAC and guardrail; its UI needs the login, runs in standalone mode and lists the Haiku model; an llm-agent run shows in analytics under its agent and session, with cost and its prompt |

Scenarios 1-25 run against the controller gateway when it is deployed, else against the standalone gateway
(same MCP policies). `task test:e2e` runs all 35 (about 2 minutes); add `-- -m "not slow"` to skip scenario 5. `task test:all` adds the
unit tests and `verify`.

## After a laptop restart

```bash
task cluster:up && task unseal:vault && task verify
```

Vault keeps its data on the Raft volume. It always starts sealed; agents and the server cannot get credentials until
it is unsealed.

## Tear down

```bash
task clean   # deletes the cluster and vault-init.json, keeps .env (asks first)
```
