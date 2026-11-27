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

# Earlier revisions kept the key for the controller gateway's LLM route
kubectl delete secret "${SECRET}" -n agentgateway-system --ignore-not-found >/dev/null 2>&1 || true

restart() {
  if kubectl get deploy/agentgateway -n "${NS}" >/dev/null 2>&1; then
    kubectl rollout restart deploy/agentgateway -n "${NS}" >/dev/null
    kubectl rollout status deploy/agentgateway -n "${NS}" --timeout=3m >/dev/null
    log "Restarted the standalone gateway to load the key"
  fi
}

if [ -z "${ANTHROPIC_API_KEY:-}" ]; then
  if kubectl get secret "${SECRET}" -n "${NS}" >/dev/null 2>&1; then
    kubectl delete secret "${SECRET}" -n "${NS}" >/dev/null
    restart
  fi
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
before="$(kubectl get secret "${SECRET}" -n "${NS}" -o jsonpath='{.metadata.resourceVersion}' 2>/dev/null || true)"
printf '%s' "${ANTHROPIC_API_KEY}" \
  | kubectl create secret generic "${SECRET}" -n "${NS}" --from-file=ANTHROPIC_API_KEY=/dev/stdin \
    --dry-run=client -o yaml \
  | kubectl apply -f - >/dev/null
after="$(kubectl get secret "${SECRET}" -n "${NS}" -o jsonpath='{.metadata.resourceVersion}')"
log "Secret ${NS}/${SECRET} written from ANTHROPIC_API_KEY"
[ "${before}" = "${after}" ] || restart
