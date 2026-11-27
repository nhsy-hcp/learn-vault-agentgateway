#!/bin/bash
# Apply the Gateway, its JWT and access-log policies, then the MCP backend, route and backend
# policy and the Anthropic LLM route (k8s/llm), and wait for the proxy and policy status. Vault must be
# unsealed and config:oidc done first: the controller fetches Vault's JWKS when the JWT policy is
# applied. Safe to re-run.
#
# Usage: scripts/deploy-gateway.sh
set -euo pipefail
# shellcheck source=scripts/lib.sh
source "$(dirname "$0")/lib.sh"

GW_NS="agentgateway-system"

kubectl get deploy/mcp-server -n mcp >/dev/null 2>&1 \
  || { err "mcp/mcp-server missing - run task deploy:mcp-server first"; exit 1; }

# The UI basic-auth Secret must exist before its policy is applied
kubectl create namespace "${GW_NS}" --dry-run=client -o yaml | kubectl apply -f - >/dev/null
scripts/ui-password.sh
# Before any route: a malformed ANTHROPIC_API_KEY stops here, not halfway through the apply
scripts/anthropic-secret.sh
kubectl apply -f k8s/gateway/
# Earlier lab revisions proxied the admin server through a Gateway API route; remove those objects
kubectl delete agentgatewaypolicy/agentgateway-ui httproute/agentgateway-ui \
  agentgatewaybackend/agentgateway-admin -n "${GW_NS}" --ignore-not-found >/dev/null
kubectl apply -f k8s/mcp-server/backend.yaml -f k8s/mcp-server/route.yaml \
  -f k8s/mcp-server/policy-backend.yaml
kubectl apply -f k8s/llm/

kubectl wait --for=condition=Programmed gateway/agentgateway-proxy -n "${GW_NS}" --timeout=3m
kubectl rollout status deploy/agentgateway-proxy -n "${GW_NS}" --timeout=3m

for p in "${GW_NS}/jwt-vault" "${GW_NS}/accesslog-agent" "mcp/orders-mcp" \
  "${GW_NS}/anthropic-rbac" "${GW_NS}/anthropic-backend"; do
  # Policy conditions live per ancestor (status.ancestors[].conditions), not in status.conditions
  for c in Accepted Attached; do
    kubectl wait --for=jsonpath="{.status.ancestors[0].conditions[?(@.type==\"${c}\")].status}"=True \
      "agentgatewaypolicy/${p#*/}" -n "${p%/*}" --timeout=2m >/dev/null
  done
  log "Policy ${p}: Accepted, Attached"
done
kubectl wait --for=jsonpath='{.status.parents[0].conditions[?(@.type=="Accepted")].status}'=True \
  httproute/orders-mcp -n mcp --timeout=2m
kubectl wait --for=jsonpath='{.status.parents[0].conditions[?(@.type=="Accepted")].status}'=True \
  httproute/anthropic -n "${GW_NS}" --timeout=2m
log "Gateway ready: MCP on http://localhost:13000/mcp, LLM on /anthropic, admin UI on http://localhost:15000/ui/ (task ui)"
