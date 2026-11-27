# learn-vault-agentgateway

AI agents on k3d call an orders MCP server through [agentgateway](https://agentgateway.dev) without holding any
static secret. Each agent pod exchanges its Kubernetes ServiceAccount token for a short-lived Vault identity JWT;
agentgateway checks that JWT, filters and refuses tools per role, and applies a guardrail. The same gateway carries a
third agent's Claude Haiku calls: agents send only their JWT, and the gateway adds the Anthropic API key. agentgateway
runs in standalone mode (configured by its own file), so its full admin UI works: models, costs per agent and
session, logs and the chat and MCP playgrounds (`task ui`). The MCP server queries PostgreSQL with its own dynamic
Vault database user. Everything speaks the latest MCP spec revision, 2026-07-28
(stateless: no handshake, no sessions).

![Architecture](docs/images/architecture.png)

| Agent | Vault entity role | Tools it can see and call |
| --- | --- | --- |
| `orders-agent` | `operator` | `list_orders`, `get_order`, `cancel_order`, `whoami` |
| `reporting-agent` | `reader` | `list_orders`, `get_order`, `whoami` |
| `llm-agent` | `llm` | No MCP tools; only the gateway's LLM route (Claude Haiku) |

No agent may export orders in bulk: `list_orders` with `limit` over 50 is rejected by the gateway guardrail.

## Prerequisites

- To run the lab: kubectl, helm, k3d, docker or podman, jq, task, uv, envsubst, openssl and curl. Check them with
  `task deps`.
- To lint (optional): pre-commit, shellcheck, gitleaks, yamllint, hadolint and ruff. `task lint` checks them first.
- To render the diagrams (optional): Graphviz (`task docs:diagrams`).

Host ports, both bound to 127.0.0.1: 8200 (Vault) and 13000 (agentgateway: LLM, MCP and its admin UI at `/ui`).

## Quick start

```bash
task init             # pre-commit hooks, Helm repo, .env, both uv projects
task all              # cluster, Vault, OIDC, PostgreSQL, MCP server, agentgateway, agents, verify (about 6 min)
task test:all         # unit tests, verify and all 36 e2e scenarios: the one-command acceptance check
task llm              # llm-agent asks Claude Haiku through the gateway (needs ANTHROPIC_API_KEY in .env)
task ui               # agentgateway's admin UI on localhost:13000/ui/ (password copied to the clipboard)
task demo:rbac        # readers list and get orders; only operators cancel
task demo:db-revoke   # revoke the server's database user; the next call recovers with a new one
task logs:gateway     # follow the gateway access log: agent, role, session, tool, model, cost
```

After a laptop restart, run `task cluster:up && task unseal:vault && task gateway:reload`. To delete the lab, run `task clean` (it keeps `.env`).

## Documentation

- [Walkthrough and demo scenarios](docs/walkthrough.md)
- [Troubleshooting](docs/troubleshooting.md)

## License

[Mozilla Public License 2.0](LICENSE)
