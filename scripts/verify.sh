#!/bin/bash
# Quick health check of the running lab: policies attached, unauthenticated requests refused, an
# agent pod can exchange its ServiceAccount token and list its tools through both gateways, the LLM
# route refuses a non-llm role (no Anthropic call is made, so no key is needed), and the standalone
# UI needs its login. Safe to re-run.
#
# Usage: scripts/verify.sh
set -euo pipefail
# shellcheck source=scripts/lib.sh
source "$(dirname "$0")/lib.sh"

GATEWAY="${MCP_GATEWAY_URL:-http://localhost:13000/mcp}"
fail=0

for p in agentgateway-system/jwt-vault agentgateway-system/accesslog-agent mcp/orders-mcp; do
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

out="$(kubectl exec -n "${AGENTS_NS}" deploy/reporting-agent -- agent-client list)"
if echo "${out}" | jq -e '.protocol == "2026-07-28" and (.tools | sort) == ["get_order", "list_orders", "whoami"]' >/dev/null; then
  log "ok    reporting-agent pod: ${out}"
else
  err "reporting-agent pod: ${out}"; fail=1
fi

# Standalone gateway (namespace agentgateway): MCP with the same RBAC, LLM only for role llm
out="$(kubectl exec -n "${AGENTS_NS}" deploy/reporting-agent -- agent-client --gateway standalone list)"
if echo "${out}" | jq -e '(.tools | sort) == ["get_order", "list_orders", "whoami"]' >/dev/null; then
  log "ok    reporting-agent via the standalone gateway: ${out}"
else
  err "reporting-agent via the standalone gateway: ${out}"; fail=1
fi
# Exit code 2 with status 403: a valid JWT whose role is not llm is refused (no Anthropic call is made)
out="$(kubectl exec -n "${AGENTS_NS}" deploy/reporting-agent -- agent-llm --agent reporting-agent hi || true)"
if echo "${out}" | jq -e '.status == 403' >/dev/null; then
  log "ok    reporting-agent on the LLM route -> 403"
else
  err "reporting-agent on the LLM route: ${out}"; fail=1
fi
# The standalone admin UI: its own gateway with basic auth (port-forward, like task ui)
kubectl port-forward -n agentgateway deploy/agentgateway 16007:8081 >/dev/null 2>&1 &
pf=$!
code=""
for _ in $(seq 1 20); do
  code="$(curl -s -o /dev/null -w '%{http_code}' http://localhost:16007/ui/ || true)"
  [ "${code}" = "401" ] && break
  sleep 0.5
done
# The password may have been generated during this run (after task loaded .env): read the file. It goes to
# curl on stdin (-K -), never as an argument.
pw="$(grep -E '^(export )?AGW_UI_PASSWORD=' .env 2>/dev/null | tail -1 | cut -d= -f2- || true)"
mode="$(printf 'user = "%s:%s"\n' "${AGW_UI_USER:-admin}" "${pw}" \
  | curl -s -K - http://localhost:16007/api/runtime \
  | jq -r '.ui.gatewayMode + "/" + .ui.configStoreMode' 2>/dev/null || true)"
kill "${pf}" 2>/dev/null || true
if [ "${code}" = "401" ] && [ "${mode}" = "standalone/hybrid" ]; then
  log "ok    standalone UI: login required, runtime ${mode}"
else
  err "standalone UI: without login ${code:-none} (want 401), runtime ${mode:-none} (want standalone/hybrid)"; fail=1
fi

[ "${fail}" -eq 0 ] && log "verify passed" || { err "verify failed"; exit 1; }
