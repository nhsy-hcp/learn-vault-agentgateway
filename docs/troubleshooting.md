# Troubleshooting

| Symptom | Cause | Fix |
| --- | --- | --- |
| Every request gets 401 after Vault was re-initialised | The gateway still has the old JWKS | `task config:oidc gateway:reload` |
| Every request gets 401 on a lab left running for weeks | Vault rotated the signing key (every 30 days) and the gateway still has the old JWKS | `task gateway:reload` |
| A removed or renamed agent still works | Tasks only add or update agents; removing a line from `vault/agents.txt` leaves its Vault role, entity and pod | `task clean && task all` |
| 401 with a fresh token | `iss` differs from the policy issuer (Vault `issuer` reset) | `task config:oidc`; check `task token` shows `iss=http://vault.vault.svc.cluster.local:8200/v1/identity/oidc` |
| `task token` fails with `serviceaccounts "…" not found` | Agent ServiceAccounts not created yet | `task deploy:agents` |
| Vault login `service account name not authorized` | SA token used with another agent's Vault role | Use the role named after the ServiceAccount |
| Vault login `permission denied` from the laptop | Token minted for the wrong audience | `kubectl create token … --audience vault` (the client does this) |
| Vault calls fail after `task down` / `cluster:up` | Raft Vault is sealed after a restart | `task unseal:vault` |
| Agent pods stay in `Init:0/1` | `vault-agent-init` cannot log in: Vault sealed, or `config:oidc` not run | `task unseal:vault` (or `task config:oidc`); `kubectl logs -n agents deploy/<agent> -c vault-agent-init` |
| `verify` reports containers `agent` only, no `vault-agent` | The pod was created while the injector was down (its webhook ignores failures) | `task install:vault`, then `task deploy:agents` |
| Pod log shows `"token_source": "vault"` | `/vault/secrets/jwt` missing or under 30 s left (e.g. the laptop slept); the CLI exchanged the SA token itself | None; the sidecar's next re-read fixes it (`kubectl logs -n agents deploy/<agent> -c vault-agent`) |
| S2 fails with `exp - iat` 300, or S46 fails, on a lab built before the injector | Old `mcp-gateway` TTL, no injector or no sidecars | `task install:vault config:oidc deploy:agents` |
| HTTP 406 from the gateway | Missing `Accept: application/json, text/event-stream` | Send both media types |
| `-32020` header/body mismatch | `Mcp-Name` or `Mcp-Method` header differs from the JSON-RPC body | Let the SDK set the headers |
| Port 8200 or 13000 already allocated | Another lab cluster is running | Stop it (`k3d cluster stop <name>`) |
| `test_bypass_without_jwt_401` fails to start its probe pod | Agent image not imported | `task build` |
| MCP server logs `rejected request: …` after Vault was re-initialised | Tokens from the new Vault use a new key id; the server refetches the JWKS on an unknown `kid`, but the gateway may still hold the old JWKS | `task gateway:reload` |
| `config:db-secret` fails with `auth/kubernetes/ missing` | Run out of order | `task config:oidc` first, then `task config:db-secret` |
| Tool calls fail and the server logs `db_login_failed` repeatedly | Vault sealed, or the `mcp-server` Kubernetes auth role or `database/roles/mcp-orders` missing | `task unseal:vault`, then `task config:db-secret` |
| `database/config/orders` keeps the old password after PostgreSQL was recreated | The connection is only written once; its root password was rotated for the old database | `task clean && task all` (or delete `database/config/orders` and re-run `task config:db-secret`) |
| localhost:8200 or :13000 refuses connections from another machine | Host ports are bound to 127.0.0.1 only | By design; use the laptop itself |
| `task config:anthropic` says the key does not start with `sk-ant-` | The variable name or quotes were pasted into the value | Fix the line in `.env` |
| `agent-llm` returns status 401 `x-api-key header is required` or `invalid x-api-key` | The Secret is missing or holds a wrong key | Set `ANTHROPIC_API_KEY=sk-ant-...` in `.env` (value only), then `task config:anthropic` (restarts the gateway) |
| `agent-llm` returns status 403 `authorization failed` | The agent's role is not `llm`, or the path is not a Messages or chat endpoint | Use `llm-agent` (`task llm`); roles are set in `vault/agents.txt` |
| LLM calls hang or fail with a connection error | The gateway cannot reach api.anthropic.com | Check the laptop's internet access and the container runtime's proxy settings |
| The gateway pod restarts with `failed to load JWKS` | Vault is sealed or was re-initialised (after `task down` / `cluster:up`) | `task unseal:vault`, then `task gateway:reload` |
| `task ui` login fails | The gateway reads the htpasswd hash at start-up | `task ui:password` (restarts it) |
| The Playground answers 403 | The pasted token is not an llm JWT (chat) or has no tools (MCP) | `task token AGENT=llm-agent` for chat, `task token AGENT=orders-agent` for MCP |
| MCP calls do not appear in the UI's Logs or Analytics | agentgateway records LLM requests only in its request log | See `task logs:gateway` |
| The UI's Costs page shows no prices, or "Refresh base costs" fails | The refresh downloads from GitHub and cannot write a read-only config | Prices come from `k8s/gateway/catalog/model-catalog.json`; edit it and run `task deploy:gateway` |
| A UI change fails with `403 UI is configured as read-only` | The UI is read-only on purpose (`config.storage.mode: readOnly`) | Change `k8s/gateway/config.yaml` and run `task deploy:gateway` |
| An agent pod gets 403 on `/ui` or `/api/*` | The UI only answers the laptop (`ui.policies.authorization`) | By design; use `task ui` on the laptop |
| `deploy:terraform-mcp` times out, pod in `ImagePullBackOff` | The cluster cannot pull `hashicorp/terraform-mcp-server` from Docker Hub | Check internet access; or `docker pull` it on the laptop and `k3d image import hashicorp/terraform-mcp-server:1.4.1 -c agw-mcp-auth` |
| Terraform tools return a `dial` or timeout error | No HTTPS egress from the cluster to registry.terraform.io (the NetworkPolicy allows DNS and 443 outside the cluster) | Check the laptop's internet access and the container runtime's proxy settings |
| The Terraform MCP server enables every toolset, or binds 127.0.0.1 | `TRANSPORT_MODE`, `TRANSPORT_HOST`, `TRANSPORT_PORT` or `MCP_ENDPOINT` set as env vars switch it to env-only start-up, which ignores the flags | Configure it with flags only (`k8s/terraform-mcp/deployment.yaml`) |
| `/terraform/mcp` answers 403 from the server | A request with an `Origin` header (strict CORS); the gateway removes it | Check `requestHeaderModifier` on the `terraform-mcp` route |
| Terraform tools fail with rate-limit errors | The server's own limit (`MCP_RATE_LIMIT_GLOBAL`/`_SESSION`, raised to 50:100) | Raise it in `k8s/terraform-mcp/deployment.yaml` |
| `task ui` gets 403 | The UI's source rule refuses the k3s pod network `10.42.0.0/16`, and the laptop's traffic arrives from inside it (Service without `externalTrafficPolicy: Local`, or another pod CIDR) | Check the source in `task logs:gateway`; run `task deploy:gateway`, or adjust `ui.policies.authorization` in `k8s/gateway/config.yaml` |
