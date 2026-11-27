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
| Port 8200, 13000 or 15000 already allocated | Another lab cluster is running | Stop it (`k3d cluster stop <name>`) |
| `test_bypass_without_jwt_401` fails to start its probe pod | Agent image not imported | `task build` |
| MCP server logs `rejected request: …` after Vault was re-initialised | Tokens from the new Vault use a new key id; the server refetches the JWKS on an unknown `kid`, but the gateway may still hold the old JWKS | `task gateway:reload` |
| `config:db-secret` fails with `auth/kubernetes/ missing` | Run out of order | `task config:oidc` first, then `task config:db-secret` |
| Tool calls fail and the server logs `db_login_failed` repeatedly | Vault sealed, or the `mcp-server` Kubernetes auth role or `database/roles/mcp-orders` missing | `task unseal:vault`, then `task config:db-secret` |
| `database/config/orders` keeps the old password after PostgreSQL was recreated | The connection is only written once; its root password was rotated for the old database | `task clean && task all` (or delete `database/config/orders` and re-run `task config:db-secret`) |
| UI Settings says "UI policies require the UI to be exposed on a gateway" | You opened the UI on the admin address (e.g. a `kubectl port-forward` to 15000) instead of the UI gateway | Use http://localhost:15000/ui/ (`task ui`), which is the UI gateway with `ui.policies` |
| UI login fails after `task ui:password` | The proxy reads the hash at start-up | `task ui:password` restarts it; otherwise `kubectl rollout restart deploy/agentgateway-proxy -n agentgateway-system` |
| http://localhost:15000 refuses connections from another machine | Host ports are bound to 127.0.0.1 only | By design; use the laptop itself |
| `agent-llm` returns status 401 `x-api-key header is required` or `invalid x-api-key` | The Secret is missing or holds a wrong key | Set `ANTHROPIC_API_KEY=sk-ant-...` in `.env` (value only, no repeated `ANTHROPIC_API_KEY=`), then `task config:anthropic` |
| `task config:anthropic` says the key does not start with `sk-ant-` | The variable name or quotes were pasted into the value | Fix the line in `.env` |
| `agent-llm` returns status 403 `authorization failed` | The agent's role is not `llm` | Use `llm-agent` (`task llm`); roles are set in `vault/agents.txt` |
| LLM calls hang or fail with a connection error | The proxy pod cannot reach api.anthropic.com | Check the laptop's internet access and proxy settings for the container runtime |
| `verify` fails with `agent-llm: executable file not found` on an existing lab | The agent image predates the LLM route | `task config:oidc build deploy:agents deploy:gateway` |
| An llm JWT gets 404 on `/anthropic/v1/models`, batches or files | Only the Messages API is routed | By design (keeps the model pin) |
| The admin UI's LLM → Models page is empty and has no Chat Playground | Controller mode shows only `AgentgatewayModel` resources there; the lab's route is an `AgentgatewayBackend` | Expected; see the route under Traffic → Routes and the calls in `task logs:gateway` |
