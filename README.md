# learn-vault-agentgateway

AI agents on k3d call two MCP servers, an orders server and HashiCorp's Terraform MCP server, through
[agentgateway](https://agentgateway.dev) without holding any static secret. Each server has its own endpoint
(`/orders/mcp`, `/terraform/mcp`) with its own RBAC and guardrail. In each agent pod a Vault Agent sidecar exchanges
the pod's Kubernetes ServiceAccount token for a short-lived Vault identity JWT; agentgateway checks that JWT, filters
and refuses tools per role, and applies a guardrail. The same gateway carries another agent's Claude Haiku calls:
agents send only their JWT, and the gateway adds the Anthropic API key. agentgateway runs in standalone mode
(configured by its own file), so its full admin UI works: models, costs per agent and session, logs and the chat and
MCP playgrounds (`task ui`). The orders MCP server queries PostgreSQL with its own dynamic Vault database user; the
Terraform MCP server uses only the public registry and holds no credential. Everything speaks the latest MCP spec
revision, 2026-07-28 (stateless: no handshake, no sessions).

![Architecture](docs/images/architecture.png)

| Agent | Vault entity role | `/orders/mcp` (and `/mcp`) | `/terraform/mcp` |
| --- | --- | --- | --- |
| `orders-agent` | `operator` | `list_orders`, `get_order`, `cancel_order`, `whoami` | none |
| `reporting-agent` | `reader` | `list_orders`, `get_order`, `whoami` | `get_latest_provider_version`, `get_provider_capabilities`, `search_provider_docs` |
| `infra-agent` | `infra` | none | all 9 public-registry tools |
| `llm-agent` | `llm` | none; only the gateway's LLM route (Claude Haiku) | none |

`/mcp` is a copy of `/orders/mcp` for the admin UI's MCP Playground. Guardrails: no agent may export orders in bulk
(`list_orders` with `limit` over 50), and Terraform tools that take a provider namespace are limited to official (`hashicorp`) providers (the doc-ID,
module and policy tools are `infra` only and not covered).

## Prerequisites

- To run the lab: kubectl, helm, k3d, docker or podman, jq, task, uv, envsubst, openssl and curl. Check them with
  `task deps`.
- To lint (optional): pre-commit, shellcheck, gitleaks, yamllint, hadolint and ruff. `task lint` checks them first.
- To render the diagrams (optional): Graphviz (`task docs:diagrams`).

Host ports, both bound to 127.0.0.1: 8200 (Vault) and 13000 (agentgateway: LLM, MCP and its admin UI at `/ui`).
The Terraform MCP server needs internet access from the cluster (Docker Hub for its image, registry.terraform.io).

## Quick start

```bash
task init             # pre-commit hooks, Helm repo, .env, both uv projects
task all              # cluster, Vault, OIDC, PostgreSQL, MCP servers, agentgateway, agents, verify (about 6 min)
task test:all         # unit tests, verify and all 46 e2e scenarios: the one-command acceptance check
task llm              # llm-agent asks Claude Haiku through the gateway (needs ANTHROPIC_API_KEY in .env)
task ui               # agentgateway's admin UI on localhost:13000/ui/ (password copied to the clipboard)
task demo:rbac        # readers list and get orders; only operators cancel
task demo:db-revoke   # revoke the server's database user; the next call recovers with a new one
task demo:terraform   # the Terraform MCP server on /terraform/mcp: RBAC, guardrail, no credential upstream
task logs:gateway     # follow the gateway access log: agent, role, session, tool, model, cost
```

After a laptop restart, run `task cluster:up && task unseal:vault && task gateway:reload`. To delete the lab, run `task clean` (it keeps `.env`).

## Documentation

- [Walkthrough and demo scenarios](docs/walkthrough.md)
- [Troubleshooting](docs/troubleshooting.md)

## License

[Mozilla Public License 2.0](LICENSE)
