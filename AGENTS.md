# AGENTS.md

Rules and orientation for AI agents working in this repository.

## Purpose

A local lab (learn-vault-agentgateway) showing agentgateway v1.7.0 enforcing JWT auth, per-tool RBAC and a
guardrail on MCP 2026-07-28 in front of two MCP servers: an orders server (`/orders/mcp`, copied on `/mcp` for the
UI's MCP Playground) and HashiCorp's Terraform MCP server (`/terraform/mcp`, public registry tools only, no
credential). Agent JWTs are minted by Vault identity OIDC in exchange for each pod's Kubernetes ServiceAccount
token, which a Vault Agent Injector sidecar in each agent pod exchanges; the server's PostgreSQL user is a Vault
dynamic credential the server fetches with its own ServiceAccount token. agentgateway runs in
standalone mode (namespace `gateway`, config file `k8s/gateway/config.yaml`, no Kubernetes controller or CRDs) on
one port, 13000, for MCP, LLM (Claude Haiku, `role: llm` only) and its read-only admin UI (`task ui`). The
walkthrough is `docs/walkthrough.md`.

## Rules

- Write files only inside this project.
- Temporary files go in `.tmp/`, plans go in `.plans/`.
- All automation runs through `task`. Logic longer than about 20 lines goes in `scripts/*.sh`, which must start with
  `#!/bin/bash` and `set -euo pipefail` and pass shellcheck.
- Never hardcode secrets. `vault-init.json`, `.env` and `*.lic` are git-ignored. Add new environment variables to
  `.env.template`.
- Stage files by explicit path only, and never use `--no-verify`. Run `task lint` before every commit.
- Commit messages follow Conventional Commits (`type: description`, lowercase).
- No static credentials: no AppRole, API keys or long-lived tokens. Pods authenticate only with their
  projected ServiceAccount token (aud `vault`): agents' Vault Agent sidecars exchange it for a short-lived JWT, which
  the gateway passes upstream; the MCP server exchanges it for a dynamic PostgreSQL user. Exceptions:
  - the upstream provider key `ANTHROPIC_API_KEY`: in `.env` and the Secret `gateway/anthropic-api-key`
    (`scripts/anthropic-secret.sh`, sent on stdin), read only by the gateway. Agent pods must never hold it;
  - the admin UI login (`AGW_UI_PASSWORD` in `.env`, only its apr1 hash in the cluster). The gateway accepts
    Vault JWTs only for MCP and LLM; its UI's Virtual API Keys stay disabled.
- Diagrams: flows are sequence diagrams (`docs/diagrams/sequence.py`); the architecture overview has no arrows.
- Python 3.12 with uv: `app/` (MCP server) and `client/` (agent CLIs, e2e tests) are separate projects. Both use the
  `mcp` SDK 2.x and must keep MCP 2026-07-28 as the default protocol.
- Vault configuration runs as `kubectl exec vault-0 -n vault -- vault ...` through `vault_cmd` / `vault_cmd_in` in
  `scripts/lib.sh` (or `scripts/vault.sh`), with the root token read from `vault-init.json` and sent on stdin, never
  as an argument. Every config step must be safe to re-run.

## Layout

| Path | Contents |
| --- | --- |
| `Taskfile.yml` | All tasks; version pins at the top |
| `scripts/` | Bash helpers invoked from the Taskfile |
| `vault/` | Vault Helm values, policies, `agents.txt` (agent to gateway role), PostgreSQL manifest and bootstrap SQL |
| `k8s/` | `gateway/` agentgateway (config, Deployment, PVC, Service, NetworkPolicy; `catalog/` its model price catalog), `mcp-server/` the orders server's NetworkPolicy (namespace `orders-mcp`), `terraform-mcp/` the Terraform MCP server (Deployment, Service, NetworkPolicy), `agents/` ServiceAccounts and the agents' egress NetworkPolicy |
| `templates/` | MCP server and agent Deployments rendered with `envsubst` (agents carry the Vault Agent Injector annotations) |
| `app/`, `client/` | MCP server; agent CLIs (`agent-client` for MCP, `agent-llm` for Claude) with unit and e2e tests |
| `docs/` | Walkthrough, troubleshooting, diagram sources (`docs/diagrams`) and rendered images |
| `.github/workflows/ci.yml` | Lint and unit tests; e2e on k3d only when started manually (skipped under act). Doc-only pushes do not trigger CI. Tools come from `scripts/ci-install-tools.sh` |

## Common tasks

| Task | Does |
| --- | --- |
| `task init` | Installs pre-commit hooks, adds the Helm repo, creates `.env`, syncs both uv projects |
| `task deps` | Checks the CLI tools the lab needs; lint tools are listed as optional (`task lint` requires them) |
| `task all` (`up`) | Builds the whole lab: cluster, Vault, OIDC, PostgreSQL, MCP servers, agentgateway, agents, verify |
| `task down` | Stops the cluster, keeping its data; afterwards run `task cluster:up` and `task unseal:vault` |
| `task lint` | Runs every pre-commit hook plus a full-history gitleaks scan |
| `task test` | Runs the server and client unit tests (no cluster) |
| `task test:e2e` | Runs the 46 e2e scenarios on the running lab (the live Haiku call is skipped without a key) |
| `task config:anthropic` / `task llm` | Copy `ANTHROPIC_API_KEY` into the gateway's Secret (restarts it); ask Haiku from the `llm-agent` pod |
| `task ui` / `task ui:password` | Open agentgateway's admin UI on localhost:13000/ui/ and copy its password; set or generate the login in `.env` |
| `task test:all` | Unit tests, `verify` and `test:e2e` |
| `task demo:*` | Runs one scenario group verbosely (see `docs/walkthrough.md`, Scenarios) |
| `task test:ci` | Runs lint and the unit tests; with `E2E=true`, also builds the lab and runs `test:all` |
| `task docs:diagrams` | Renders the diagrams (needs Graphviz) |
| `task clean` | Deletes the cluster, then `vault-init.json` (kept if the delete fails) and temporary files; keeps `.env` |

For the full list, run `task --list`.

## Workflow for agents

1. Run `task deps` first and stop if anything is missing. Scripts must run on macOS `/bin/bash` 3.2, so no
   associative arrays and no `mapfile`.
2. Run tasks in order. If a step fails, stop and report rather than improvising changes.
3. Use `localhost:8200` for Vault and `localhost:13000` for agentgateway from the laptop (`/orders/mcp`,
   `/terraform/mcp`, `/mcp`, `/v1/*`, `/ui/`),
   and `kubectl exec vault-0` for Vault configuration.
4. Vault must be unsealed and `config:oidc` done before `deploy:gateway` (the gateway fetches the JWKS at start-up
   and exits if it cannot).
