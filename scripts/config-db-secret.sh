#!/bin/bash
# Database secrets engine for the MCP server's PostgreSQL access, and the Kubernetes auth role the
# server logs in with. Needs config:oidc first (it enables auth/kubernetes/). Safe to re-run: an
# existing connection is left alone (its root password is already rotated).
#
#   - database/config/orders: connection as vault_admin, password rotated straight away (rotate-root)
#   - database/roles/mcp-orders: users IN ROLE mcp_orders (SELECT orders.items, UPDATE status)
#   - auth/kubernetes/role/mcp-server: SA orders-mcp/mcp-server, aud vault, policy mcp-server
#
# Usage: scripts/config-db-secret.sh <default_ttl> <max_ttl>
set -euo pipefail
# shellcheck source=scripts/lib.sh
source "$(dirname "$0")/lib.sh"

DEFAULT_TTL="${1:-10m}"
MAX_TTL="${2:-30m}"
PG_HOST="postgres.postgres.svc.cluster.local:5432"

VAULT_TOKEN="$(root_token)"
export VAULT_TOKEN

vault_cmd auth list -format=json | jq -e 'has("kubernetes/")' >/dev/null \
  || { err "auth/kubernetes/ missing - run task config:oidc first"; exit 1; }

if vault_cmd secrets list -format=json | jq -e 'has("database/")' >/dev/null; then
  log "database/ already enabled"
else
  vault_cmd secrets enable database >/dev/null
  log "database/ enabled"
fi

if vault_cmd read database/config/orders >/dev/null 2>&1; then
  log "database/config/orders exists"
else
  # The bootstrap password goes on stdin (password=-), never on the command line
  # shellcheck disable=SC2016 # {{username}}/{{password}} are Vault templates, not shell
  kubectl get secret postgres-credentials -n postgres -o jsonpath='{.data.vault-admin-password}' \
    | base64 --decode | vault_cmd_in write database/config/orders \
    plugin_name=postgresql-database-plugin \
    connection_url="postgresql://{{username}}:{{password}}@${PG_HOST}/orders?sslmode=disable" \
    allowed_roles=mcp-orders username=vault_admin password=- \
    password_authentication=scram-sha-256 >/dev/null
  log "Wrote database/config/orders"
fi
# Every run: a write whose rotation was interrupted is still rotated, and only Vault knows the password
vault_cmd write -f database/rotate-root/orders >/dev/null
log "Rotated the vault_admin password (rotate-root)"

# Revocation ends the user's sessions, then drops it. VALID UNTIL is a second guard.
vault_cmd write database/roles/mcp-orders db_name=orders \
  default_ttl="${DEFAULT_TTL}" max_ttl="${MAX_TTL}" \
  creation_statements="CREATE ROLE \"{{name}}\" WITH LOGIN PASSWORD '{{password}}' VALID UNTIL '{{expiration}}' IN ROLE mcp_orders;" \
  revocation_statements="SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE usename = '{{name}}'; DROP ROLE IF EXISTS \"{{name}}\";" >/dev/null
log "database/roles/mcp-orders (ttl ${DEFAULT_TTL}/${MAX_TTL})"

vault_cmd_in policy write mcp-server - < vault/policies/mcp-server.hcl >/dev/null
vault_cmd write auth/kubernetes/role/mcp-server \
  bound_service_account_names=mcp-server bound_service_account_namespaces=orders-mcp \
  audience=vault token_policies=mcp-server token_ttl=10m token_max_ttl=15m >/dev/null
log "Kubernetes auth role mcp-server -> policy mcp-server"
