#!/bin/bash
# Quick health check of the running lab: unauthenticated requests are refused, an agent pod can exchange its
# ServiceAccount token and list its tools through agentgateway, the LLM route refuses a non-llm role (no
# Anthropic call is made, so no key is needed), and the admin UI needs its login. Safe to re-run.
#
# Usage: scripts/verify.sh
set -euo pipefail
# shellcheck source=scripts/lib.sh
source "$(dirname "$0")/lib.sh"

BASE="http://localhost:13000"
fail=0

# The gateway may still be starting after a deploy
code=""
for _ in $(seq 1 20); do
  code="$(curl -s -o /dev/null -w '%{http_code}' "${BASE}/mcp" -H 'content-type: application/json' \
    -H 'accept: application/json, text/event-stream' \
    -d '{"jsonrpc":"2.0","id":1,"method":"server/discover"}' || true)"
  [ "${code}" = "401" ] && break
  sleep 0.5
done
if [ "${code}" = "401" ]; then log "ok    MCP without a token -> 401"; else err "MCP without a token -> ${code:-none} (want 401)"; fail=1; fi

out="$(kubectl exec -n "${AGENTS_NS}" deploy/reporting-agent -- agent-client list)"
if echo "${out}" | jq -e '.protocol == "2026-07-28" and (.tools | sort) == ["get_order", "list_orders", "whoami"]' >/dev/null; then
  log "ok    reporting-agent pod: ${out}"
else
  err "reporting-agent pod: ${out}"; fail=1
fi

# Exit code 2 with status 403: a valid JWT whose role is not llm is refused (no Anthropic call is made)
out="$(kubectl exec -n "${AGENTS_NS}" deploy/reporting-agent -- agent-llm --agent reporting-agent hi || true)"
if echo "${out}" | jq -e '.status == 403' >/dev/null; then
  log "ok    reporting-agent on the LLM route -> 403"
else
  err "reporting-agent on the LLM route: ${out}"; fail=1
fi

# The admin UI on the same port, behind basic auth. The password may have been generated during this run
# (after task loaded .env): read the file. It goes to curl on stdin (-K -), never as an argument.
code="$(curl -s -o /dev/null -w '%{http_code}' "${BASE}/ui/" || true)"
pw="$(grep -E '^(export )?AGW_UI_PASSWORD=' .env 2>/dev/null | tail -1 | cut -d= -f2- || true)"
pw="${pw#[\"\']}"; pw="${pw%[\"\']}" # dotenv-style optional quotes, as task reads them
mode="$(printf 'user = "%s:%s"\n' "${AGW_UI_USER:-admin}" "${pw}" \
  | curl -s -K - "${BASE}/api/runtime" \
  | jq -r '.ui.gatewayMode + "/" + .ui.configStoreMode' 2>/dev/null || true)"
if [ "${code}" = "401" ] && [ "${mode}" = "standalone/readOnly" ]; then
  log "ok    admin UI: login required, runtime ${mode}"
else
  err "admin UI: without login ${code:-none} (want 401), runtime ${mode:-none} (want standalone/readOnly)"; fail=1
fi

[ "${fail}" -eq 0 ] && log "verify passed" || { err "verify failed"; exit 1; }
