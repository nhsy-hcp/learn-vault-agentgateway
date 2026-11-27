#!/bin/bash
# Quick health check of the running lab: policies attached, unauthenticated requests refused, an
# agent pod can exchange its ServiceAccount token and list its tools, and the LLM route refuses a
# non-llm role (no Anthropic call is made, so no key is needed). Safe to re-run.
#
# Usage: scripts/verify.sh
set -euo pipefail
# shellcheck source=scripts/lib.sh
source "$(dirname "$0")/lib.sh"

GATEWAY="${MCP_GATEWAY_URL:-http://localhost:13000/mcp}"
fail=0

for p in agentgateway-system/jwt-vault agentgateway-system/accesslog-agent mcp/orders-mcp \
  agentgateway-system/anthropic-rbac agentgateway-system/anthropic-backend; do
  status="$(kubectl get agentgatewaypolicy "${p#*/}" -n "${p%/*}" \
    -o jsonpath='{range .status.ancestors[0].conditions[*]}{.type}={.status} {end}')"
  if echo "${status}" | grep -q 'Accepted=True' && echo "${status}" | grep -q 'Attached=True'; then
    log "ok    policy ${p}: ${status}"
  else
    err "policy ${p}: ${status:-no status}"; fail=1
  fi
done

code="$(curl -s -o /dev/null -w '%{http_code}' "${GATEWAY}" -H 'content-type: application/json' \
  -H 'accept: application/json, text/event-stream' -d '{"jsonrpc":"2.0","id":1,"method":"server/discover"}')"
if [ "${code}" = "401" ]; then log "ok    no token -> 401"; else err "no token -> ${code} (want 401)"; fail=1; fi

code="$(curl -s -o /dev/null -w '%{http_code}' http://localhost:15000/ui/)"
if [ "${code}" = "401" ]; then log "ok    admin UI without login -> 401"; else err "admin UI without login -> ${code} (want 401)"; fail=1; fi

out="$(kubectl exec -n "${AGENTS_NS}" deploy/reporting-agent -- agent-client list)"
if echo "${out}" | jq -e '.protocol == "2026-07-28" and (.tools | sort) == ["get_order", "list_orders", "whoami"]' >/dev/null; then
  log "ok    reporting-agent pod: ${out}"
else
  err "reporting-agent pod: ${out}"; fail=1
fi

code="$(curl -s -o /dev/null -w '%{http_code}' "${GATEWAY%/mcp}/anthropic/v1/messages" \
  -H 'content-type: application/json' -d '{}')"
if [ "${code}" = "401" ]; then log "ok    LLM route without token -> 401"; else err "LLM route without token -> ${code} (want 401)"; fail=1; fi

# Exit code 2 with status 403: a valid JWT whose role is not llm is refused by the gateway
out="$(kubectl exec -n "${AGENTS_NS}" deploy/reporting-agent -- agent-llm --agent reporting-agent hi || true)"
if echo "${out}" | jq -e '.status == 403' >/dev/null; then
  log "ok    reporting-agent on the LLM route -> 403"
else
  err "reporting-agent on the LLM route: ${out}"; fail=1
fi

[ "${fail}" -eq 0 ] && log "verify passed" || { err "verify failed"; exit 1; }
