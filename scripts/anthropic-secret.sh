#!/bin/bash
# Copy ANTHROPIC_API_KEY (from .env) into the Secret agentgateway-system/anthropic-api-key, which the
# anthropic-backend policy reads (k8s/llm/policy.yaml). Only the gateway sees it; agent pods never do.
# The key is sent on stdin, never as an argument. Without a key the Secret is deleted, so a removed key
# stops working (the LLM route still deploys; live calls get 401 from Anthropic). Safe to re-run; re-run
# after changing the key.
#
# Usage: scripts/anthropic-secret.sh
set -euo pipefail
# shellcheck source=scripts/lib.sh
source "$(dirname "$0")/lib.sh"

GW_NS="agentgateway-system"
SECRET="anthropic-api-key"

if [ -z "${ANTHROPIC_API_KEY:-}" ]; then
  kubectl delete secret "${SECRET}" -n "${GW_NS}" --ignore-not-found >/dev/null 2>&1 || true
  log "ANTHROPIC_API_KEY not set in .env - no Secret ${GW_NS}/${SECRET} (live LLM calls get 401)"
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

kubectl create namespace "${GW_NS}" --dry-run=client -o yaml | kubectl apply -f - >/dev/null
# Default key "Authorization": agentgateway sends it upstream as Anthropic's x-api-key header
printf '%s' "${ANTHROPIC_API_KEY}" \
  | kubectl create secret generic "${SECRET}" -n "${GW_NS}" --from-file=Authorization=/dev/stdin \
    --dry-run=client -o yaml \
  | kubectl apply -f - >/dev/null
log "Secret ${GW_NS}/${SECRET} written from ANTHROPIC_API_KEY"
