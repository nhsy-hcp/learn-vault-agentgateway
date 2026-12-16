#!/bin/bash
# Configure Vault as the JWT issuer for agentgateway, exchanging a pod's Kubernetes ServiceAccount
# token for a short-lived Vault identity JWT. No static credentials anywhere. Safe to re-run.
#
#   - Kubernetes auth at auth/kubernetes/: Vault reviews pod tokens with its own (auto-rotated) pod
#     token, allowed by the chart's auth-delegator binding; login tokens must have aud=vault
#   - one role per agent bound to ServiceAccount agents/<agent> (1-hour login tokens, which the pods' Vault Agent
#     sidecars hold); alias name = "agents/<agent>"
#   - an entity per agent whose metadata role=<operator|reader|llm|infra> drives gateway RBAC (managed here,
#     not by anyone who can edit the ServiceAccount)
#   - issuer pinned to the in-cluster Service URL (the chart sets api_addr to the pod IP)
#   - RS256 key "agents"; roles mcp-gateway (aud mcp-gateway, 15 min), mcp-gateway-short (same aud,
#     5 s) and other-service (wrong aud)
#
# Usage: scripts/config-oidc.sh
set -euo pipefail
# shellcheck source=scripts/lib.sh
source "$(dirname "$0")/lib.sh"

VAULT_TOKEN="$(root_token)"
export VAULT_TOKEN

ISSUER="http://vault.vault.svc.cluster.local:8200"
AUDIENCE="mcp-gateway"
AGENTS_FILE="vault/agents.txt"

# Older lab revisions used AppRole; it must not linger.
if vault_cmd auth list -format=json | jq -e 'has("approle/")' >/dev/null; then
  vault_cmd auth disable approle >/dev/null
  log "AppRole auth disabled"
fi

if vault_cmd auth list -format=json | jq -e 'has("kubernetes/")' >/dev/null; then
  log "Kubernetes auth already enabled"
else
  vault_cmd auth enable kubernetes >/dev/null
  log "Kubernetes auth enabled"
fi
# No token_reviewer_jwt / CA: Vault uses its own pod token and the in-cluster CA
vault_cmd write auth/kubernetes/config kubernetes_host="https://kubernetes.default.svc:443" >/dev/null
accessor="$(vault_cmd auth list -format=json | jq -r '."kubernetes/".accessor')"

vault_cmd_in policy write mcp-agent - < vault/policies/mcp-agent.hcl >/dev/null
log "Policy mcp-agent"

log "Identity OIDC issuer ${ISSUER}"
vault_cmd write identity/oidc/config issuer="${ISSUER}" >/dev/null 2>&1

# Long rotation: the gateway loads the JWKS only at start-up, so a lab left running would start refusing tokens
vault_cmd write identity/oidc/key/agents algorithm=RS256 allowed_client_ids='*' \
  rotation_period=720h verification_ttl=24h >/dev/null
log "Signing key agents (RS256)"

# Claims: agent (entity), role (entity metadata, set below) and the pod's namespace (alias metadata
# from Kubernetes auth). iss/sub/aud/iat/exp are added by Vault.
TEMPLATE="$(printf '{"agent": {{identity.entity.name}}, "role": {{identity.entity.metadata.role}}, "k8s_namespace": {{identity.entity.aliases.%s.metadata.service_account_namespace}}}' "${accessor}")"

# name client_id(aud) ttl
write_role() {
  printf '%s' "${TEMPLATE}" | vault_cmd_in write "identity/oidc/role/$1" key=agents \
    client_id="$2" ttl="$3" template=- >/dev/null
  log "OIDC role $1 (aud=$2, ttl=$3)"
}
write_role mcp-gateway "${AUDIENCE}" 900
write_role mcp-gateway-short "${AUDIENCE}" 5
write_role other-service other-service 300

grep -v '^#' "${AGENTS_FILE}" | while read -r agent role; do
  [ -n "${agent}" ] || continue
  vault_cmd write "auth/kubernetes/role/${agent}" \
    bound_service_account_names="${agent}" bound_service_account_namespaces="${AGENTS_NS}" \
    audience=vault alias_name_source=serviceaccount_name \
    token_policies=mcp-agent token_ttl=1h token_max_ttl=1h >/dev/null

  vault_cmd write "identity/entity/name/${agent}" metadata="role=${role}" >/dev/null
  entity_id="$(vault_cmd read -field=id "identity/entity/name/${agent}")"

  # alias_name_source=serviceaccount_name -> alias name is "<namespace>/<serviceaccount>"
  alias_name="${AGENTS_NS}/${agent}"
  alias_entity="$(vault_cmd write -format=json identity/lookup/entity alias_name="${alias_name}" \
    alias_mount_accessor="${accessor}" 2>/dev/null | jq -r '.data.id // empty' || true)"
  if [ -z "${alias_entity}" ]; then
    vault_cmd write identity/entity-alias name="${alias_name}" canonical_id="${entity_id}" \
      mount_accessor="${accessor}" >/dev/null
  elif [ "${alias_entity}" != "${entity_id}" ]; then
    err "Alias ${alias_name} belongs to another entity (${alias_entity})"
    exit 1
  fi
  log "Agent ${agent}: Kubernetes role bound to ${alias_name}, entity role=${role}"
done
