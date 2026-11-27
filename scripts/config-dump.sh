#!/bin/bash
# Fetch the agentgateway proxy's live configuration (what the controller pushed over xDS) from its admin
# endpoint, which listens only on 127.0.0.1:15000 inside the pod. A short-lived port-forward reaches it;
# nothing is exposed on the host afterwards. Writes .tmp/config-dump.json and prints one view of it.
# Read-only; safe to re-run.
#
# Usage: scripts/config-dump.sh [summary|listeners|routes|policies|backends|models|all|<jq filter>]
#   scripts/config-dump.sh policies
#   scripts/config-dump.sh '.policies[] | select(.name.name == "jwt-vault")'
set -euo pipefail
# shellcheck source=scripts/lib.sh
source "$(dirname "$0")/lib.sh"

GW_NS="agentgateway-system"
LOCAL_PORT="${CONFIG_DUMP_PORT:-25000}" # not 15000: that host port may be mapped by k3d
OUT=".tmp/config-dump.json"
VIEW="${1:-summary}"

mkdir -p .tmp
kubectl port-forward -n "${GW_NS}" deploy/agentgateway-proxy "${LOCAL_PORT}:15000" >/dev/null 2>&1 &
pf=$!
trap 'kill "${pf}" 2>/dev/null || true' EXIT

for _ in $(seq 1 20); do
  curl -sf -o "${OUT}" "http://127.0.0.1:${LOCAL_PORT}/config_dump" && break
  kill -0 "${pf}" 2>/dev/null || { err "port-forward to ${GW_NS}/agentgateway-proxy failed"; exit 1; }
  sleep 0.5
done
[ -s "${OUT}" ] || { err "no config dump from 127.0.0.1:${LOCAL_PORT}"; exit 1; }

case "${VIEW}" in
  summary) ;;
  all) jq . "${OUT}"; exit 0 ;;
  listeners) jq '[.binds[].listeners[] | del(.routes, .tcpRoutes)]' "${OUT}"; exit 0 ;;
  routes) jq '[.binds[].listeners[].routes[]]' "${OUT}"; exit 0 ;;
  policies) jq '[.policies[] | {name: .name.name, namespace: .name.namespace, target, policy}]' "${OUT}"; exit 0 ;;
  backends | models) jq ".${VIEW}" "${OUT}"; exit 0 ;;
  *) jq "${VIEW}" "${OUT}"; exit 0 ;; # anything else is a jq filter
esac

jq -r '
  "listeners: \([.binds[].listeners | keys[]] | join(", "))",
  "routes:    \([.binds[].listeners[].routes | keys[]] | join(", "))",
  "backends:  \([.backends[] | .backend | (.ai.name // .mcp.name // .service.name // (keys[0]))] | join(", "))",
  "policies:  \([.policies[].name.name] | unique | join(", "))",
  "models:    \(.models | length)"
' "${OUT}"
log "Full dump: ${OUT}. More detail: task config:dump -- listeners|routes|policies|backends|models|all"
