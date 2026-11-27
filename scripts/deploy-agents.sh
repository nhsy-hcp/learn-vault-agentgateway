#!/bin/bash
# Deploy the agent ServiceAccounts and one pod per agent in vault/agents.txt (namespace agents).
# Safe to re-run.
#
# Usage: scripts/deploy-agents.sh <agent-image>
set -euo pipefail
# shellcheck source=scripts/lib.sh
source "$(dirname "$0")/lib.sh"

AGENT_IMAGE="${1:?Usage: deploy-agents.sh <agent-image>}"
OUT_DIR=".tmp/rendered/agents"
# agent-client talks to the controller gateway when it is deployed, else to the standalone one
AGENT_GATEWAY=standalone
kubectl get gateway/agentgateway-proxy -n agentgateway-system >/dev/null 2>&1 && AGENT_GATEWAY=controller
export AGENT_IMAGE AGENT_GATEWAY

kubectl apply -f k8s/agents/serviceaccounts.yaml >/dev/null
mkdir -p "${OUT_DIR}"

agents="$(grep -v '^#' vault/agents.txt | awk 'NF {print $1}')"
for AGENT in ${agents}; do
  export AGENT
  existed=false
  kubectl get "deploy/${AGENT}" -n "${AGENTS_NS}" >/dev/null 2>&1 && existed=true
  # shellcheck disable=SC2016 # literal ${VAR} names for envsubst, not expansions
  envsubst '${AGENT} ${AGENT_IMAGE} ${AGENT_GATEWAY}' < templates/agent.yaml.tpl > "${OUT_DIR}/${AGENT}.yaml"
  kubectl apply -f "${OUT_DIR}/${AGENT}.yaml" >/dev/null
  [ "${existed}" = true ] && kubectl rollout restart "deploy/${AGENT}" -n "${AGENTS_NS}" >/dev/null
  log "Applied agent ${AGENT} (MCP via the ${AGENT_GATEWAY} gateway)"
done
for AGENT in ${agents}; do
  kubectl rollout status "deploy/${AGENT}" -n "${AGENTS_NS}" --timeout=3m
done
