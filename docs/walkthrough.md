# Walkthrough: agentgateway, Vault JWTs and dynamic PostgreSQL credentials

Agent pods call two MCP servers through agentgateway, each on its own endpoint: an orders server (`/orders/mcp`) and
HashiCorp's Terraform MCP server (`/terraform/mcp`). Another agent calls Claude Haiku through the same gateway. agentgateway runs in **standalone mode**: configured by its own file (`k8s/gateway/config.yaml`), not by a
Kubernetes controller, which is what turns on its full admin UI (models, costs, sessions, logs and the
playgrounds). Neither the agents nor the server hold a static secret: each pod proves who it is with its projected
Kubernetes ServiceAccount token, and Vault turns that into something short-lived. Agents get a 15-minute JWT for the
gateway, fetched and kept fresh by a Vault Agent sidecar in each pod; the server gets a 10-minute PostgreSQL user.
The Anthropic API key stays in the gateway.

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
| Cluster | `cluster:up` | k3d `agw-mcp-auth`; host ports 8200 (Vault) and 13000 (agentgateway: LLM, MCP and the admin UI), both on 127.0.0.1 |
| Vault | `install` (= `install:vault`, `init:vault`, `unseal:vault`, `config:vault`) | Vault CE 2.2.1, single-node Raft, unsealed, audit to stdout; the Vault Agent Injector (`vault-agent-injector`) |
| Identity | `config:oidc` | `auth/kubernetes`, one role (1-hour login tokens) and entity per agent, OIDC key `agents`, roles `mcp-gateway`, `mcp-gateway-short`, `other-service` |
| Database | `install:postgres`, `config:db-secret` | Database `orders`, connection `orders` (root rotated), role `mcp-orders`, Kubernetes auth role `mcp-server` |
| Server | `deploy:mcp-server` | Images built and imported; `orders-mcp/mcp-server` with its own ServiceAccount |
| Terraform server | `deploy:terraform-mcp` | `terraform-mcp/terraform-mcp` (`hashicorp/terraform-mcp-server:1.4.1`, public registry tools, no credential) |
| Gateway | `deploy:gateway` | `gateway/agentgateway` from `k8s/gateway/`: config, model price catalog, PVC, the UI login (`ui:password`) and the Anthropic key Secret (`config:anthropic`) |
| Agents | `deploy:agents`, `verify` | `agents/orders-agent`, `agents/reporting-agent`, `agents/llm-agent` and `agents/infra-agent` pods, each with a Vault Agent sidecar |

## The identities

| Identity | ServiceAccount | Vault login | Gets |
| --- | --- | --- | --- |
| `orders-agent` | `agents/orders-agent` | `auth/kubernetes/role/orders-agent` | JWT with `role: operator` |
| `reporting-agent` | `agents/reporting-agent` | `auth/kubernetes/role/reporting-agent` | JWT with `role: reader` |
| `llm-agent` | `agents/llm-agent` | `auth/kubernetes/role/llm-agent` | JWT with `role: llm` (LLM only, no MCP tools) |
| `infra-agent` | `agents/infra-agent` | `auth/kubernetes/role/infra-agent` | JWT with `role: infra` (Terraform tools only) |
| orders MCP server | `orders-mcp/mcp-server` | `auth/kubernetes/role/mcp-server` | `database/creds/mcp-orders`: a `v-…` user in group `mcp_orders` |

The role claim comes from the Vault entity's metadata (`vault/agents.txt`), not from anything on the
ServiceAccount, so editing Kubernetes objects cannot escalate an agent. The agent and
orders server pods set `automountServiceAccountToken: false` and mount only a projected token with
`audience: vault`; the gateway and Terraform server pods mount no token at all.

The JWT claims template:

```json
{"agent": {{identity.entity.name}}, "role": {{identity.entity.metadata.role}},
 "k8s_namespace": {{identity.entity.aliases.<k8s-accessor>.metadata.service_account_namespace}}}
```

### How an agent pod gets its JWT

The Vault Agent Injector adds two containers to each agent pod (annotations in `templates/agent.yaml.tpl`):
`vault-agent-init` logs in with the pod's `aud=vault` projected token (`auth/kubernetes/role/<agent>`), writes the JWT
from `identity/oidc/token/mcp-gateway` to `/vault/secrets/jwt` (an in-memory volume) and exits; the `vault-agent`
sidecar then logs in itself and gets a 1-hour Vault token (policy `mcp-agent`), which it cannot extend past the hour:
after about 43 minutes it renews it once, gets only the remaining time and logs in again straight away. It re-reads
the JWT at each login and at least every 10 minutes. The JWT has no Vault lease, so Agent cannot tell when it expires:
the interval (`template-static-secret-render-interval`, re-read after about 9 minutes with jitter) keeps more than 5
minutes on the 15-minute token in the file.

The CLIs (`agent-client`, `agent-llm`) read that file (`JWT_FILE`). If it is missing, belongs to another agent, has
less than 30 s left or another OIDC role is asked for, they exchange the SA token themselves as before
(`client/src/agent_client/mint.py`); the pod log records which (`token_source`: `file` or `vault`). On the laptop,
`task token` and the tokens the e2e tests mint themselves always come from that exchange, with `kubectl create token`.

```bash
kubectl logs -n agents deploy/orders-agent -c vault-agent   # a login about every 43 min, one "rendered" line per re-read
task agent AGENT=orders-agent -- call whoami
task logs:agents                                            # token_exchanged ... "token_source": "file" (Ctrl-C)
```

A lab built before the sidecars needs `task install:vault config:oidc deploy:agents` (see
[Troubleshooting](troubleshooting.md)).

## The gateway

![Gateway policies](images/policy-chain.png)

One agentgateway pod (`gateway/agentgateway`, Service `agentgateway.gateway.svc.cluster.local:13000`) serves three
kinds of traffic on one port, each with its own authentication (`k8s/gateway/config.yaml`). Each MCP server has its
own endpoint, with its own policies:

| Path | Who | Rules |
| --- | --- | --- |
| `/orders/mcp` | `agent-client` (default `--server orders`) | route `orders-mcp`: strict Vault JWT (issuer and audience pinned, JWKS from Vault in-cluster); `mcpAuthorization` tool RBAC by role; `mcpGuardrails` bulk-export guardrail; `backendAuth.passthrough` (the server verifies the JWT again) |
| `/mcp` | the UI's MCP Playground (`--server playground`) | the top-level `mcp:` block, which always serves `/mcp`: the same target and the same policies as `orders-mcp` (shared YAML anchors; scenario 37 checks they match) |
| `/terraform/mcp` | `agent-client --server terraform` | route `terraform-mcp`: the same JWT check; RBAC `infra` all registry tools, `reader` three lookups that take a provider namespace; guardrail: the provider namespace must be `hashicorp` (`get_provider_details` takes only a doc ID, and the module and policy tools take none, so they are not covered; only `infra` has them); no `backendAuth` and `requestHeaderModifier` removes `Authorization`, `TFE_TOKEN`, `TFE_ADDRESS`, `TFE_SKIP_TLS_VERIFY` and `Origin`, so no credential reaches the server |
| `/v1/messages`, `/v1/messages/count_tokens`, `/v1/chat/completions` | `agent-llm` (`llm-agent`), the Chat Playground | `llm.policies`: strict Vault JWT with `role: llm`; other paths and roles get `403`. `claude-haiku-5-5` is the only model (others get `404 model_not_found`); the gateway adds the Anthropic key |
| `/ui`, `/api/*` | you, from this laptop | `ui.policies`: basic auth (`AGW_UI_PASSWORD`) and only the laptop as source: agent pods get `403` even with the password |

The admin API (`/config_dump`, `/quitquitquit`) stays on the pod's loopback (127.0.0.1:15000); on 13000 those paths
fall to the LLM route and need a JWT. A Vault JWT does not open the UI, and the UI login does not open LLM or MCP.

The RBAC rule is one CEL expression:

```cel
(mcp.tool.name in ["list_orders", "get_order", "whoami"] && jwt.role in ["operator", "reader"]) ||
(mcp.tool.name == "cancel_order" && jwt.role == "operator")
```

| Other pieces | File | Does |
| --- | --- | --- |
| Access log | `frontendPolicies.accessLog` in `config.yaml` | Adds `agent`, `agent_role`, `session`, `mcp_method`, `mcp_tool`, `mcp_protocol`; LLM calls also carry `gen_ai.*` model and tokens and `agw.ai.usage.cost.total` |
| Request log | `config.database` on the PVC `agentgateway-data` | SQLite behind the UI's Analytics and Logs (LLM requests, with prompts) |
| NetworkPolicy | `k8s/gateway/networkpolicy.yaml`, `k8s/mcp-server/networkpolicy.yaml`, `k8s/terraform-mcp/networkpolicy.yaml`, `k8s/agents/networkpolicy.yaml`, `vault/postgres/postgres.yaml` | The gateway accepts port 13000 from the agents and the laptop only; agent pods may only connect to other pods, nothing outside the cluster; only the gateway reaches the MCP servers; the Terraform server may only reach DNS and HTTPS outside the cluster; only the orders server and Vault reach PostgreSQL |

## The Terraform MCP server

![Terraform MCP call through agentgateway](images/terraform-flow.png)

`hashicorp/terraform-mcp-server:1.4.1` runs in namespace `terraform-mcp` with the `registry` toolset only (provider,
module and policy lookups in the public Terraform Registry), streamable HTTP, stateless, and
`ENABLE_TF_OPERATIONS=false`. It has no `TFE_TOKEN` and no ServiceAccount token, so it cannot reach HCP Terraform.
It is configured with flags only: any of `TRANSPORT_MODE`, `TRANSPORT_HOST`, `TRANSPORT_PORT` or `MCP_ENDPOINT` in
its environment switches it to an env-only start-up that ignores the flags (and enables every toolset).

The server would accept a token per request (`Authorization: Bearer` or a `TFE_TOKEN` header), so the gateway must
not pass the agent's Vault JWT through: the `terraform-mcp` route has no `backendAuth` and removes those headers
(plus `TFE_SKIP_TLS_VERIFY`, and `Origin`, which the server's strict CORS refuses). Scenario 43 proves it with a header echo in the server's place.

The server speaks MCP 2025-11-25 only. The gateway negotiates that version with it, so `agent-client --server
terraform` reports `2025-11-25`, while `/orders/mcp` stays on 2026-07-28.

```bash
task agent AGENT=infra-agent -- --server terraform list                    # the 9 registry tools
task agent AGENT=infra-agent -- --server terraform call get_latest_provider_version namespace=hashicorp name=vault
task agent AGENT=infra-agent -- --server terraform call get_latest_provider_version namespace=someone name=x  # guardrail
task agent AGENT=reporting-agent -- --server terraform list                # three namespace lookups
```

## The LLM route

![LLM call through agentgateway](images/llm-flow.png)

The Anthropic key goes from `ANTHROPIC_API_KEY` in `.env` into the Secret `gateway/anthropic-api-key`
(`task config:anthropic`, on stdin) and reaches only the gateway, as an env var read at start-up. Without a key the
gateway still runs, and live calls get `401` from Anthropic.

```bash
task llm                                   # llm-agent pod: a Haiku reply with model, tokens and session
task llm -- 'Name three Vault auth methods.'
LLM_AGENT=orders-agent task llm            # 403: role operator may not use the LLM route
```

## The admin UI

`task ui` opens http://localhost:13000/ui/ and copies the password (`AGW_UI_PASSWORD` in `.env`, user `admin`) to
the clipboard, then exits. The UI and its Playgrounds share the gateway's port and origin.

| Page | Shows |
| --- | --- |
| LLM → Models, Providers | `claude-haiku-5-5`, the only model; the Anthropic provider |
| LLM → Analytics | Tokens, cost or requests over time, grouped by model, **User** (the agent) or **Group** (the agent session, `x-agent-session-id`) |
| LLM → Logs | Every LLM call with prompt, response, tokens, cost and duration (`frontendPolicies.accessLog.database.llm: full`) |
| LLM → Costs | The catalog source: the `anthropic` part of agentgateway's v1.7.0 price catalog, shipped as `k8s/gateway/catalog/model-catalog.json` and listed in `config.modelCatalog`. Analytics and Logs costs use it; the page lists only sources and inline custom costs, not the catalog's prices |
| LLM → Chat Playground | Chat with Haiku; paste `task token AGENT=llm-agent` as the raw API key |
| MCP → Servers, Tool Playground | The orders server on `/mcp` (the Playground only calls `/mcp`, a copy of `/orders/mcp`); initialise and call tools with `task token AGENT=orders-agent` as the bearer token |

Things to know about the UI:
- **Read-only.** `config.storage.mode: readOnly`: the UI shows the config but cannot change it (edits get
  `403 UI is configured as read-only`). The file is the only source, so Haiku stays the only model and the JWT
  and RBAC policies cannot be changed from the UI.
- **No Virtual API Keys.** The page is shown but keys are not enabled; the gateway accepts Vault JWTs only.
- **Laptop only.** The UI refuses any source in the pod network (10.42.0.0/16). The Service keeps source addresses
  (`externalTrafficPolicy: Local`), so the laptop's traffic arrives from k3d's load balancer and a pod cannot hide
  behind the NodePort; the agents' egress policy blocks the load balancer and the host port. An agent pod gets `401` without the password and `403` with it, so it can
  tell a right password from a wrong one, but cannot use the UI.
- **Spend from the UI.** The Chat Playground uses the gateway's Anthropic key.
- **Request log.** The SQLite database on the PVC holds LLM requests only; MCP calls are in `task logs:gateway`.
- **Costs → Refresh base costs** downloads a newer catalog from GitHub and cannot write a read-only config. To change
  prices, edit `k8s/gateway/catalog/model-catalog.json` (see its README) and run `task deploy:gateway`.

## The database

![Dynamic database credentials](images/dynamic-db.png)

`mcp_orders` may `SELECT` `orders.items` and `UPDATE` only its `status` and `cancelled_by` columns. It has no grant
on `payments.card_tokens`, which sits in the same database. `cancel_order` records the calling agent (from the
verified JWT) in `cancelled_by`. `task db:users` lists the `v-…` users Vault has created.

## MCP 2026-07-28 on the wire

The SDK client sends `server/discover` first, then self-contained requests with no `initialize` and no
`Mcp-Session-Id`:

```http
POST /orders/mcp
Authorization: Bearer <vault-jwt>
MCP-Protocol-Version: 2026-07-28
Mcp-Method: tools/call
Mcp-Name: cancel_order

{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"cancel_order","arguments":{"order_id":3},
 "_meta":{"io.modelcontextprotocol/protocolVersion":"2026-07-28", ...}}}
```

A client pinned to the 2025-11-25 handshake still works, under the same policies.

## Watching the demo

- Gateway: `task logs:gateway` prints one JSON line per request with `agent`, `agent_role`, `session`,
  `mcp_method`, `mcp_tool` and `mcp_protocol`, and for LLM calls the `gen_ai.*` model and token fields and the cost.
- Agents: `task logs:agents` prints one JSON line per step from the pods: `token_exchanged` (role, expiry,
  `token_source`: the sidecar's `file` or a `vault` exchange) or `token_exchange_failed`, then the outcome:
  `tools_listed`, `tool_called`, `tool_refused`, `tool_error` or `call_failed` (e.g. gateway down) for MCP,
  `llm_replied`, `llm_refused` or `llm_unreachable` for Claude. Lines carry the tool result or Claude's reply but
  never a token. This is the agent's own account; the gateway log is the one based on the verified JWT.
- Admin UI: `task ui` (models, costs, sessions, logs, playgrounds, the live config under Raw Configuration).
- Server: `task logs` shows `authorised agent=… role=…`, `creds_acquired user=v-…` and `db_login_failed`.
- Vault: `task logs:vault` shows every Kubernetes login, token mint and database lease. Agent CLI calls add none
  while the sidecar's JWT is fresh; each sidecar reads a new JWT at least every 10 minutes and logs in again
  about every 43 minutes.
- Database: `task db:users`.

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
| 2, 6, 7, 46 | `task demo:exchange` | The JWT carries `agent`, `role` and `k8s_namespace`; another agent's SA token or an API-server-audience token is refused by Vault; the sidecar's JWT in `/vault/secrets/jwt` is accepted by the gateway and used by the CLI |
| 5 | `task demo:expiry` | A 5 s token is refused once `exp` plus the gateway's 60 s clock skew has passed (about 1 min) |
| 8 | `task demo:revoke` | A deleted pod's SA token can no longer log in to Vault |
| 9-13, 17, 18 | `task demo:rbac` | Readers see three tools; `cancel_order` gives HTTP 400 / `-32602`; a spoofed `Mcp-Name` header is not executed; operators cancel and PostgreSQL records who; the same from inside the pods, which hold only the Vault-audience token and the JWT their sidecar renders from it |
| 14, 42 | `task demo:guardrail` | `list_orders` with `limit` over 50 returns `isError: true` for every role; so does a non-hashicorp Terraform provider |
| 15, 16 | `task demo:protocol` | The SDK settles on 2026-07-28; a legacy handshake client gets the same RBAC |
| 19, 20, 44 | `task demo:bypass` | Calling the servers directly: `401` without a JWT, refused by NetworkPolicy from the agents namespace |
| 21, 31 | `task demo:audit` | The access-log line names agent, role, tool and protocol (and the model for an LLM call) |
| 22-24 | `task demo:db` | The server's user is a Vault `v-…` user with an expiry, can only read orders and update status, and Vault has rotated the bootstrap admin password |
| 25 | `task demo:db-revoke` | Revoking the server's leases drops its user; the next tool call gets a new one |
| 26-32 | `task demo:llm` | The LLM route: `401` without or with a bad JWT, `403` for reader and operator, no MCP tools for `role: llm`, a Haiku reply and `404` for any other model (skipped without a key), no key in any agent pod, the access log names agent, model and tokens, other Anthropic endpoints (models, batches, files) get `403` |
| 33-36 | `task demo:gateway` | MCP calls show in the gateway log under their session with RBAC and guardrail; the UI needs its login, runs read-only and lists the Haiku model; an llm-agent run shows in analytics under its agent and session, with cost and its prompt; one port keeps UI and traffic apart (a JWT does not open the UI, the UI login does not open LLM or MCP, agent pods are refused by the UI, also through the NodePort, and cannot reach k3d's load balancer or the host port) |
| 37-45 | `task demo:terraform` | `/mcp` gives the same tools, refusals and guardrail as `/orders/mcp`; `infra-agent` sees the 9 registry tools unprefixed and looks up a real provider version; readers see three lookups; each endpoint serves only its own server's tools; non-`hashicorp` providers are rejected; `401` without a JWT on every endpoint and no credential header reaches the Terraform server; agent pods cannot reach it directly; it negotiates MCP 2025-11-25 |

`task test:e2e` runs all 46 (about 2.5 minutes); add `-- -m "not slow"` to skip scenario 5. `task test:all` adds the
unit tests and `verify`.

## After a laptop restart

```bash
task cluster:up && task unseal:vault && task gateway:reload && task verify
```

Vault keeps its data on the Raft volume. It always starts sealed; agents and the server cannot get credentials until
it is unsealed, and the gateway restarts until it can load Vault's JWKS (`gateway:reload` restarts it at once). The
agent pods wait in `Init` until then: their in-memory JWT is gone, and `vault-agent-init` retries every 10 s at most.
`verify` waits for them.

## Tear down

```bash
task clean   # deletes the cluster and vault-init.json, keeps .env (asks first)
```

If the cluster cannot be deleted (for example the container runtime is down), `task clean` stops and keeps
`vault-init.json`, so Vault can still be unsealed.
