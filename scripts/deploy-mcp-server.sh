#!/bin/bash
# Deploy the MCP server into namespace mcp. It holds no static credential: it verifies the Vault JWT
# that agentgateway passes through against Vault's JWKS, and logs in to Vault with its projected
# ServiceAccount token for a dynamic PostgreSQL user. Safe to re-run.
#
# Usage: scripts/deploy-mcp-server.sh <app-image>
set -euo pipefail
# shellcheck source=scripts/lib.sh
source "$(dirname "$0")/lib.sh"

APP_IMAGE="${1:?Usage: deploy-mcp-server.sh <app-image>}"
OUT_DIR=".tmp/rendered"
NS="mcp"

kubectl create namespace "${NS}" --dry-run=client -o yaml | kubectl apply -f - >/dev/null

# Earlier lab revisions used a static upstream API key; remove it if present
kubectl delete secret mcp-upstream-key -n "${NS}" --ignore-not-found >/dev/null

existed=false
kubectl get deploy/mcp-server -n "${NS}" >/dev/null 2>&1 && existed=true

export APP_IMAGE
mkdir -p "${OUT_DIR}"
# shellcheck disable=SC2016 # literal ${VAR} names for envsubst, not expansions
envsubst '${APP_IMAGE}' < templates/mcp-server.yaml.tpl > "${OUT_DIR}/mcp-server.yaml"
kubectl apply -f "${OUT_DIR}/mcp-server.yaml"
kubectl apply -f k8s/mcp-server/networkpolicy.yaml
# Pick up a rebuilt image with the same tag
[ "${existed}" = true ] && kubectl rollout restart deploy/mcp-server -n "${NS}" >/dev/null
kubectl rollout status deploy/mcp-server -n "${NS}" --timeout=3m
