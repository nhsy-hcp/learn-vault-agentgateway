#!/bin/bash
# Deploy the standalone agentgateway (namespace agentgateway): UI login Secret, Anthropic key Secret,
# config, PVC, Deployment, Service and NetworkPolicy, then wait for it. Vault must be unsealed and
# config:oidc done first: the gateway fetches Vault's JWKS at start-up and exits if it cannot. Safe to
# re-run; a config change rolls the pod (checksum annotation).
#
# Usage: scripts/deploy-standalone.sh
set -euo pipefail
# shellcheck source=scripts/lib.sh
source "$(dirname "$0")/lib.sh"

NS="agentgateway"

kubectl apply -f k8s/standalone/namespace.yaml >/dev/null
scripts/ui-password.sh
scripts/anthropic-secret.sh
# Earlier revisions named the NetworkPolicy agentgateway-from-agents (agents namespace only)
kubectl delete networkpolicy agentgateway-from-agents -n "${NS}" --ignore-not-found >/dev/null
kubectl apply -f k8s/standalone/ >/dev/null
# The MCP server must accept the standalone gateway too
kubectl apply -f k8s/mcp-server/networkpolicy.yaml >/dev/null

checksum="$(shasum -a 256 k8s/standalone/config.yaml | cut -c1-16)"
kubectl patch deploy/agentgateway -n "${NS}" --type merge \
  -p "{\"spec\":{\"template\":{\"metadata\":{\"annotations\":{\"lab/config-checksum\":\"${checksum}\"}}}}}" >/dev/null
kubectl rollout status deploy/agentgateway -n "${NS}" --timeout=3m
log "Standalone gateway ready: LLM and MCP on agentgateway.${NS}:14000 (task ui for its UI)"
