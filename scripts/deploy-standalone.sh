#!/bin/bash
# Deploy the standalone agentgateway (namespace agentgateway): UI login Secret, Anthropic key Secret,
# config, PVC, Deployment, Service and NetworkPolicy, then roll it once if any input changed and wait. Vault must be unsealed and
# config:oidc done first: the gateway fetches Vault's JWKS at start-up and exits if it cannot. Safe to
# re-run; a config change rolls the pod (checksum annotation).
#
# Usage: scripts/deploy-standalone.sh
set -euo pipefail
# shellcheck source=scripts/lib.sh
source "$(dirname "$0")/lib.sh"

NS="agentgateway"

kubectl apply -f k8s/standalone/namespace.yaml >/dev/null
# Secrets and manifests first, then one roll: a fixed config is applied before anything waits on a pod
NO_RESTART=1 scripts/ui-password.sh
NO_RESTART=1 scripts/anthropic-secret.sh
kubectl create configmap agentgateway-model-catalog -n "${NS}" \
  --from-file=model-catalog.json=k8s/standalone/catalog/model-catalog.json --dry-run=client -o yaml \
  | kubectl apply -f - >/dev/null
kubectl apply -f k8s/standalone/ >/dev/null
# The MCP server must accept the standalone gateway too
kubectl apply -f k8s/mcp-server/networkpolicy.yaml >/dev/null

scripts/restart-standalone.sh
log "Standalone gateway ready: LLM and MCP on agentgateway.${NS}:14000 (task ui for its UI)"
