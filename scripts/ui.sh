#!/bin/bash
# Open the standalone agentgateway's admin UI (Models, Costs, Analytics, Logs, Chat and MCP Playgrounds)
# and copy its password to the clipboard. k3d maps the UI gateway to localhost:16006 and the LLM/MCP port
# the Playgrounds call to localhost:14000 (scripts/cluster-up.sh), so nothing keeps running.
#
# Usage: scripts/ui.sh
set -euo pipefail
# shellcheck source=scripts/lib.sh
source "$(dirname "$0")/lib.sh"

URL="http://localhost:16006/ui/" # must be localhost:16006: the gateway's CORS allows that origin only

[ -n "${AGW_UI_PASSWORD:-}" ] || { err "AGW_UI_PASSWORD not set - run task ui:password"; exit 1; }
code="$(curl -s -o /dev/null -w '%{http_code}' "${URL}" || true)"
if [ "${code}" != "401" ] && [ "${code}" != "200" ]; then
  err "${URL} answers ${code:-nothing} - is the lab up (task deploy:standalone)? Clusters created before"
  err "the standalone gateway lack the 16006 and 14000 port mappings: task clean && task all"
  exit 1
fi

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
echo "             task token AGENT=orders-agent (MCP)."
if command -v open >/dev/null 2>&1; then
  open "${URL}"
elif command -v xdg-open >/dev/null 2>&1; then
  xdg-open "${URL}" >/dev/null 2>&1 || true
fi
