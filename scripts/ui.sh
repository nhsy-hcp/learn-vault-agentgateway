#!/bin/bash
# Open the standalone agentgateway's admin UI (Models, Costs, Analytics, Logs, Chat and MCP Playgrounds,
# Virtual Keys) and copy its password to the clipboard. Two port-forwards, both on localhost only: the UI
# gateway (16006 -> 8081, basic auth) and the LLM/MCP port the Playgrounds call (14000 -> 14000).
# Runs until Ctrl-C.
#
# Usage: scripts/ui.sh
set -euo pipefail
# shellcheck source=scripts/lib.sh
source "$(dirname "$0")/lib.sh"

NS="agentgateway"
URL="http://localhost:16006/ui/" # must be localhost:16006: the gateway's CORS allows that origin only

[ -n "${AGW_UI_PASSWORD:-}" ] || { err "AGW_UI_PASSWORD not set - run task ui:password"; exit 1; }
kubectl rollout status deploy/agentgateway -n "${NS}" --timeout=2m >/dev/null

kubectl port-forward -n "${NS}" deploy/agentgateway 16006:8081 14000:14000 >/dev/null &
pf=$!
trap 'kill "${pf}" 2>/dev/null || true' EXIT INT TERM
for _ in $(seq 1 20); do
  code="$(curl -s -o /dev/null -w '%{http_code}' http://localhost:16006/ui/ || true)"
  [ "${code}" = "401" ] || [ "${code}" = "200" ] && break
  kill -0 "${pf}" 2>/dev/null || { err "port-forward to ${NS}/agentgateway failed"; exit 1; }
  sleep 0.5
done

echo "URL:      ${URL}"
echo "User:     ${AGW_UI_USER:-admin}"
# printf is a shell builtin: the password never appears in a process argument list
if command -v pbcopy >/dev/null 2>&1; then
  printf '%s' "${AGW_UI_PASSWORD}" | pbcopy
  echo "Password: copied to the clipboard (AGW_UI_PASSWORD in .env)"
else
  echo "Password: AGW_UI_PASSWORD in .env (pbcopy not available)"
fi
echo "Playgrounds: paste a Vault JWT as the Bearer token - task token AGENT=llm-agent (chat) or"
echo "             task token AGENT=orders-agent (MCP). Ctrl-C to stop."
if command -v open >/dev/null 2>&1; then
  open "${URL}"
elif command -v xdg-open >/dev/null 2>&1; then
  xdg-open "${URL}" >/dev/null 2>&1 || true
fi
wait "${pf}"
