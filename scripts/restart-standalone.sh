#!/bin/bash
# Roll the standalone gateway when its config file, model catalog or one of its Secrets changed. It reads all of them
# only at start-up (the htpasswd and the Anthropic key as env vars), so a checksum over the ConfigMap file
# and the Secrets' resourceVersions goes into a pod annotation: unchanged inputs mean no restart. Safe to
# re-run; does nothing if the gateway is not deployed yet.
#
# Usage: scripts/restart-standalone.sh
set -euo pipefail
# shellcheck source=scripts/lib.sh
source "$(dirname "$0")/lib.sh"

NS="agentgateway"
kubectl get deploy/agentgateway -n "${NS}" >/dev/null 2>&1 || exit 0

versions=""
for s in agentgateway-ui-htpasswd anthropic-api-key; do
  versions="${versions}${s}=$(kubectl get secret "${s}" -n "${NS}" -o jsonpath='{.metadata.resourceVersion}' 2>/dev/null || true);"
done
checksum="$({ cat k8s/standalone/config.yaml k8s/standalone/catalog/model-catalog.json; printf '%s' "${versions}"; } \
  | shasum -a 256 | cut -c1-16)"
current="$(kubectl get deploy/agentgateway -n "${NS}" \
  -o jsonpath='{.spec.template.metadata.annotations.lab/inputs-checksum}' 2>/dev/null || true)"
if [ "${checksum}" != "${current}" ]; then
  kubectl patch deploy/agentgateway -n "${NS}" --type merge \
    -p "{\"spec\":{\"template\":{\"metadata\":{\"annotations\":{\"lab/inputs-checksum\":\"${checksum}\"}}}}}" >/dev/null
  log "Standalone gateway config or Secrets changed: rolling it"
fi
kubectl rollout status deploy/agentgateway -n "${NS}" --timeout=3m >/dev/null
