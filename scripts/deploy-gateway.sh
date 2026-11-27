#!/bin/bash
# Deploy agentgateway (standalone mode, namespace gateway): UI login Secret, Anthropic key Secret, model
# catalog, config, PVC, Deployment, Service and NetworkPolicy, then roll it once if any input changed and
# wait. Vault must be unsealed and config:oidc done first: the gateway fetches Vault's JWKS at start-up and
# exits if it cannot. Safe to re-run.
#
# Usage: scripts/deploy-gateway.sh
set -euo pipefail
# shellcheck source=scripts/lib.sh
source "$(dirname "$0")/lib.sh"

NS="gateway"

kubectl apply -f k8s/gateway/namespace.yaml >/dev/null
# Secrets and manifests first, then one roll: a fixed config is applied before anything waits on a pod
NO_RESTART=1 scripts/ui-password.sh
NO_RESTART=1 scripts/anthropic-secret.sh
kubectl create configmap agentgateway-model-catalog -n "${NS}" \
  --from-file=model-catalog.json=k8s/gateway/catalog/model-catalog.json --dry-run=client -o yaml \
  | kubectl apply -f - >/dev/null
kubectl apply -f k8s/gateway/ >/dev/null
# Only the gateway may reach the MCP server
kubectl apply -f k8s/mcp-server/networkpolicy.yaml >/dev/null

REQUIRE=1 scripts/restart-gateway.sh
log "Gateway ready: LLM, MCP and the UI on http://localhost:13000 (agentgateway.${NS}:13000 in the cluster; task ui)"
