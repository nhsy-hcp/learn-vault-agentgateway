# Troubleshooting

| Symptom | Cause | Fix |
| --- | --- | --- |
| Every request gets 401 after Vault was re-initialised | The controller cached the old JWKS | `task config:oidc gateway:reload` |
| 401 with a fresh token | `iss` differs from the policy issuer (Vault `issuer` reset) | `task config:oidc`; check `task token` shows `iss=http://vault.vault.svc.cluster.local:8200/v1/identity/oidc` |
| `task token` fails with `serviceaccounts "…" not found` | Agent ServiceAccounts not created yet | `task deploy:agents` |
| Vault login `service account name not authorized` | SA token used with another agent's Vault role | Use the role named after the ServiceAccount |
| Vault login `permission denied` from the laptop | Token minted for the wrong audience | `kubectl create token … --audience vault` (the client does this) |
| Vault calls fail after `task down` / `cluster:up` | Raft Vault is sealed after a restart | `task unseal:vault` |
| `deploy:gateway` times out on a policy | Policy rejected (status under `.status.ancestors[].conditions`) | `kubectl describe agentgatewaypolicy -A` |
| HTTP 406 from the gateway | Missing `Accept: application/json, text/event-stream` | Send both media types |
| `-32020` header/body mismatch | `Mcp-Name` or `Mcp-Method` header differs from the JSON-RPC body | Let the SDK set the headers |
| Port 8200, 13000, 14000 or 16006 already allocated | Another lab cluster is running | Stop it (`k3d cluster stop <name>`) |
| `test_bypass_without_jwt_401` fails to start its probe pod | Agent image not imported | `task build` |
| MCP server logs `rejected request: …` after Vault was re-initialised | Tokens from the new Vault use a new key id; the server refetches the JWKS on an unknown `kid`, but the gateway may still hold the old JWKS | `task gateway:reload` |
| `config:db-secret` fails with `auth/kubernetes/ missing` | Run out of order | `task config:oidc` first, then `task config:db-secret` |
| Tool calls fail and the server logs `db_login_failed` repeatedly | Vault sealed, or the `mcp-server` Kubernetes auth role or `database/roles/mcp-orders` missing | `task unseal:vault`, then `task config:db-secret` |
| `database/config/orders` keeps the old password after PostgreSQL was recreated | The connection is only written once; its root password was rotated for the old database | `task clean && task all` (or delete `database/config/orders` and re-run `task config:db-secret`) |
| localhost:8200 or :13000 refuses connections from another machine | Host ports are bound to 127.0.0.1 only | By design; use the laptop itself |
| `task config:anthropic` says the key does not start with `sk-ant-` | The variable name or quotes were pasted into the value | Fix the line in `.env` |
| `agent-llm` returns status 401 `x-api-key header is required` or `invalid x-api-key` | The Secret is missing or holds a wrong key | Set `ANTHROPIC_API_KEY=sk-ant-...` in `.env` (value only), then `task config:anthropic` (restarts the standalone gateway) |
| `agent-llm` returns status 403 `authorization failed` | The agent's role is not `llm`, or the path is not a Messages or chat endpoint | Use `llm-agent` (`task llm`); roles are set in `vault/agents.txt` |
| LLM calls hang or fail with a connection error | The standalone gateway cannot reach api.anthropic.com | Check the laptop's internet access and the container runtime's proxy settings |
| The standalone gateway pod restarts with `failed to load JWKS` | Vault is sealed or was re-initialised (after `task down` / `cluster:up`) | `task unseal:vault`, then `task gateway:reload` |
| `task ui` login fails | The gateway reads the htpasswd hash at start-up | `task ui:password` (restarts it) |
| Chat or MCP Playground fails with a CORS or network error | The page was not opened as http://localhost:16006 (CORS allows that origin only) | Open it with `task ui` |
| The Playground answers 403 | The pasted token is not an llm JWT (chat) or has no tools (MCP) | `task token AGENT=llm-agent` for chat, `task token AGENT=orders-agent` for MCP |
| MCP calls do not appear in the UI's Logs or Analytics | agentgateway records LLM requests only in its request log | See `task logs:standalone` |
| `task ui` says localhost:16006 answers nothing | The cluster was created before the standalone gateway, so k3d has no 14000/16006 mappings | `task clean && task all` |
| The UI's Costs page shows no prices, or "Refresh base costs" fails | The refresh downloads from GitHub and cannot write a read-only config | Prices come from `k8s/standalone/catalog/model-catalog.json`; edit it and run `task deploy:standalone` |
| A UI change fails with `403 UI is configured as read-only` | The standalone UI is read-only on purpose (`config.storage.mode: readOnly`) | Change `k8s/standalone/config.yaml` and run `task deploy:standalone` |
| `localhost:13000` refuses connections, or `task config:dump` fails | The controller-managed gateway is off by default | `CONTROLLER=true task all` (or `CONTROLLER=true` in `.env`) |
