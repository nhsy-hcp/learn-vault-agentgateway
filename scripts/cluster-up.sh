#!/bin/bash
# Create (or start) the k3d cluster and switch kubectl context to it. Safe to re-run.
#
# Usage: scripts/cluster-up.sh <cluster-name> <k3s-image>
set -euo pipefail

CLUSTER_NAME="${1:?Usage: cluster-up.sh <cluster-name> <k3s-image>}"
K3S_IMAGE="${2:?Usage: cluster-up.sh <cluster-name> <k3s-image>}"

cluster_exists() {
  k3d cluster list --no-headers 2>/dev/null | awk '{print $1}' | grep -qx "${CLUSTER_NAME}"
}

if cluster_exists; then
  echo "Cluster '${CLUSTER_NAME}' already exists - starting if stopped."
  k3d cluster start "${CLUSTER_NAME}" 2>/dev/null || true
else
  echo "Creating cluster '${CLUSTER_NAME}' (${K3S_IMAGE})..."
  # --wait=false: Podman's journald log driver causes log-read failures during wait;
  # cluster-ready.sh is the readiness gate instead.
  # Vault is exposed on localhost:8200 (NodePort 30820), the controller-managed agentgateway on
  # localhost:13000 (NodePort 30300), and the standalone agentgateway's LLM/MCP port on localhost:14000
  # (NodePort 31400) and admin UI on localhost:16006 (NodePort 31606), all bound to 127.0.0.1 so nothing is
  # reachable from the LAN.
  # Podman occasionally fails k3d's log read during create; k3d rolls back, so retry once.
  for attempt in 1 2; do
    if k3d cluster create "${CLUSTER_NAME}" \
      --image "${K3S_IMAGE}" \
      --wait=false \
      --port 127.0.0.1:8200:30820@server:0 \
      --port 127.0.0.1:13000:30300@server:0 \
      --port 127.0.0.1:14000:31400@server:0 \
      --port 127.0.0.1:16006:31606@server:0 \
      --k3s-arg "--disable=traefik,servicelb@server:0"; then
      break
    fi
    [ "${attempt}" -eq 2 ] && { echo "ERROR: k3d cluster create failed twice" >&2; exit 1; }
    echo "k3d cluster create failed - retrying in 5s..."
    sleep 5
  done
fi

k3d kubeconfig merge "${CLUSTER_NAME}" --kubeconfig-merge-default --kubeconfig-switch-context
echo "cluster-up complete."
