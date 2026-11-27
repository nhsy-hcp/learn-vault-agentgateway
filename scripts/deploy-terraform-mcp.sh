#!/bin/bash
# Deploy HashiCorp's Terraform MCP server into namespace terraform-mcp (public registry tools, no
# credential), reachable only from agentgateway on /terraform/mcp. verify.sh checks a real registry call.
# Safe to re-run.
#
# Usage: scripts/deploy-terraform-mcp.sh
set -euo pipefail
# shellcheck source=scripts/lib.sh
source "$(dirname "$0")/lib.sh"

NS="terraform-mcp"

kubectl apply -f k8s/terraform-mcp/namespace.yaml >/dev/null
kubectl apply -f k8s/terraform-mcp/ >/dev/null
if ! kubectl rollout status deploy/terraform-mcp -n "${NS}" --timeout=3m >/dev/null; then
  err "terraform-mcp is not ready - can the cluster pull hashicorp/terraform-mcp-server from Docker Hub?"
  kubectl get pods -n "${NS}" >&2
  exit 1
fi
log "Terraform MCP server ready (terraform-mcp.${NS}:8080, via agentgateway on /terraform/mcp)"
