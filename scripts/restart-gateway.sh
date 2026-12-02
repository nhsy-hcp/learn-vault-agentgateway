#!/bin/bash
# Roll the gateway when its config file, model catalog or one of its Secrets changed. The Secrets (the htpasswd
# and the Anthropic key) are env vars, read only at start-up; it watches the config and catalog files, but a
# restart applies changes at once and waits for readiness. A checksum over the resourceVersions of the applied
# ConfigMaps and Secrets (not the local files, which may not be applied yet) goes into a pod annotation:
# unchanged inputs mean no restart. Safe to re-run; does nothing if the gateway is not deployed yet.
#
# Usage: scripts/restart-gateway.sh
set -euo pipefail
# shellcheck source=scripts/lib.sh
source "$(dirname "$0")/lib.sh"

NS="gateway"
if ! kubectl get deploy/agentgateway -n "${NS}" >/dev/null 2>&1; then
  # Not deployed yet: nothing to roll (task ui:password / config:anthropic before task all), unless the
  # caller just applied it (deploy-gateway.sh sets REQUIRE=1)
  [ "${REQUIRE:-}" = "1" ] && { err "deploy/agentgateway missing in namespace ${NS}"; exit 1; }
  exit 0
fi

versions=""
for s in configmap/agentgateway-config configmap/agentgateway-model-catalog \
  secret/agentgateway-ui-htpasswd secret/anthropic-api-key; do
  versions="${versions}${s}=$(kubectl get "${s}" -n "${NS}" -o jsonpath='{.metadata.resourceVersion}' 2>/dev/null || true);"
done
checksum="$(printf '%s' "${versions}" | shasum -a 256 | cut -c1-16)"
current="$(kubectl get deploy/agentgateway -n "${NS}" \
  -o jsonpath='{.spec.template.metadata.annotations.lab/inputs-checksum}' 2>/dev/null || true)"
if [ "${checksum}" != "${current}" ]; then
  kubectl patch deploy/agentgateway -n "${NS}" --type merge \
    -p "{\"spec\":{\"template\":{\"metadata\":{\"annotations\":{\"lab/inputs-checksum\":\"${checksum}\"}}}}}" >/dev/null
  log "Gateway config or Secrets changed: rolling it"
fi
kubectl rollout status deploy/agentgateway -n "${NS}" --timeout=3m >/dev/null
