#!/bin/bash
# Copy ANTHROPIC_API_KEY (from .env) into the Secret agentgateway/anthropic-api-key, which the standalone
# gateway reads as an env var (k8s/standalone/deployment.yaml). Only the gateway sees it; agent pods
# never do. The key is sent on stdin, never as an argument. Without a key the Secret is deleted, so a
# removed key stops working (live calls then get 401 from Anthropic). The gateway reads the key at
# start-up, so it is restarted when running. Safe to re-run; re-run after changing the key.
#
# Usage: scripts/anthropic-secret.sh
set -euo pipefail
# shellcheck source=scripts/lib.sh
source "$(dirname "$0")/lib.sh"

NS="agentgateway"
SECRET="anthropic-api-key"

# The gateway reads the key at start-up: roll it only if the Secret changed (no-op otherwise)
restart() {
  [ "${NO_RESTART:-}" = "1" ] || scripts/restart-standalone.sh
}

if [ -z "${ANTHROPIC_API_KEY:-}" ]; then
  kubectl delete secret "${SECRET}" -n "${NS}" --ignore-not-found >/dev/null
  restart
  log "ANTHROPIC_API_KEY not set in .env - no Secret ${NS}/${SECRET} (live LLM calls get 401)"
  exit 0
fi

# A real key starts with sk-ant-. Catch a pasted "ANTHROPIC_API_KEY=sk-ant-..." or quoted value early,
# instead of a 401 invalid x-api-key from Anthropic later.
case "${ANTHROPIC_API_KEY}" in
  sk-ant-*) ;;
  *)
    err "ANTHROPIC_API_KEY in .env does not start with sk-ant- (pasted the variable name or quotes twice?)"
    exit 1
    ;;
esac

kubectl create namespace "${NS}" --dry-run=client -o yaml | kubectl apply -f - >/dev/null
printf '%s' "${ANTHROPIC_API_KEY}" \
  | kubectl create secret generic "${SECRET}" -n "${NS}" --from-file=ANTHROPIC_API_KEY=/dev/stdin \
    --dry-run=client -o yaml \
  | kubectl apply -f - >/dev/null
log "Secret ${NS}/${SECRET} written from ANTHROPIC_API_KEY"
restart
