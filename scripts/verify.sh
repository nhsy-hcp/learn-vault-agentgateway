#!/bin/bash
# Quick health check of the running lab: unauthenticated requests are refused on every MCP endpoint, each agent
# pod has its Vault Agent sidecar and a rendered gateway JWT, agent pods list their tools through agentgateway
# (orders and Terraform, plus one public-registry call), the LLM route refuses a non-llm role (no Anthropic
# call is made, so no key is needed), and the admin UI needs its login. Safe to re-run.
#
# Usage: scripts/verify.sh
set -euo pipefail
# shellcheck source=scripts/lib.sh
source "$(dirname "$0")/lib.sh"

BASE="http://localhost:13000"
fail=0

# The gateway may still be starting after a deploy
discover() {
  curl -s -o /dev/null -w '%{http_code}' "${BASE}$1" -H 'content-type: application/json' \
    -H 'accept: application/json, text/event-stream' \
    -d '{"jsonrpc":"2.0","id":1,"method":"server/discover"}' || true
}
code=""
for _ in $(seq 1 20); do
  code="$(discover /orders/mcp)"
  [ "${code}" = "401" ] && break
  sleep 0.5
done
for path in /orders/mcp /mcp /terraform/mcp; do
  [ "${path}" = /orders/mcp ] || code="$(discover "${path}")"
  if [ "${code}" = "401" ]; then log "ok    MCP ${path} without a token -> 401"
  else err "MCP ${path} without a token -> ${code:-none} (want 401)"; fail=1; fi
done

# Each agent pod has its Vault Agent sidecar and a rendered gateway JWT (the injector's webhook ignores
# failures, so a pod created while it was down would silently have neither). After a restart the init
# containers wait for the unseal, hence the rollout wait; a pod still terminating after a rollout is skipped.
while read -r agent _; do
  [ -n "${agent}" ] || continue
  kubectl rollout status "deploy/${agent}" -n "${AGENTS_NS}" --timeout=3m </dev/null >/dev/null || true
  pod="$(kubectl get pod -n "${AGENTS_NS}" -l "app.kubernetes.io/name=${agent}" -o json </dev/null \
    | jq -r '[.items[] | select(.metadata.deletionTimestamp == null and .status.phase == "Running")][0]
      | if . then .metadata.name + " " + ([.spec.containers[].name] | join(",")) else "" end' || true)"
  containers="${pod#* }"; pod="${pod%% *}"
  if [ -z "${pod}" ]; then
    err "${agent}: no running pod"; fail=1
  elif [ "${containers}" != "agent,vault-agent" ]; then
    err "${agent} pod ${pod}: containers ${containers} (want agent,vault-agent: was the injector up?)"; fail=1
  elif ! kubectl exec -n "${AGENTS_NS}" "${pod}" -c agent -- test -s /vault/secrets/jwt </dev/null; then
    err "${agent} pod ${pod}: /vault/secrets/jwt missing or empty"; fail=1
  else
    log "ok    ${agent} pod: Vault Agent sidecar, /vault/secrets/jwt rendered"
  fi
done < <(grep -v '^#' vault/agents.txt)

out="$(kubectl exec -n "${AGENTS_NS}" deploy/reporting-agent -- agent-client list)"
if echo "${out}" | jq -e '.protocol == "2026-07-28" and (.tools | sort) == ["get_order", "list_orders", "whoami"]' >/dev/null; then
  log "ok    reporting-agent pod: ${out}"
else
  err "reporting-agent pod: ${out}"; fail=1
fi

out="$(kubectl exec -n "${AGENTS_NS}" deploy/infra-agent -- agent-client --server terraform list)"
if echo "${out}" | jq -e '(.tools | length) == 9 and (.tools | index("search_modules"))' >/dev/null; then
  log "ok    infra-agent pod, /terraform/mcp: $(echo "${out}" | jq -c '{protocol, tools: (.tools | length)}')"
else
  err "infra-agent pod, /terraform/mcp: ${out}"; fail=1
fi
out="$(kubectl exec -n "${AGENTS_NS}" deploy/infra-agent -- agent-client --server terraform \
  call get_latest_provider_version namespace=hashicorp name=vault || true)"
if echo "${out}" | jq -e '.isError == false' >/dev/null; then
  log "ok    public registry via the gateway: hashicorp/vault $(echo "${out}" | jq -r .text)"
else
  err "public registry via the gateway (internet egress from the cluster?): ${out}"; fail=1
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
