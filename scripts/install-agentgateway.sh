#!/bin/bash
# Helm install the agentgateway CRDs and controller (Kubernetes mode) into agentgateway-system.
# Safe to re-run.
#
# Usage: scripts/install-agentgateway.sh <version>
set -euo pipefail
# shellcheck source=scripts/lib.sh
source "$(dirname "$0")/lib.sh"

VERSION="${1:?Usage: install-agentgateway.sh <version>}"
NS="agentgateway-system"
CHARTS="oci://cr.agentgateway.dev/charts"

kubectl get crd gateways.gateway.networking.k8s.io >/dev/null 2>&1 \
  || { err "Gateway API CRDs missing - run task install:gateway-api"; exit 1; }

helm upgrade --install agentgateway-crds "${CHARTS}/agentgateway-crds" \
  --version "${VERSION}" -n "${NS}" --create-namespace
helm upgrade --install agentgateway "${CHARTS}/agentgateway" \
  --version "${VERSION}" -n "${NS}" --wait --timeout 5m
# The controller (not the chart) creates the GatewayClass; wait for it to exist first
for i in $(seq 1 60); do
  kubectl get gatewayclass/agentgateway >/dev/null 2>&1 && break
  [ "${i}" -eq 60 ] && { err "GatewayClass agentgateway was not created"; exit 1; }
  sleep 2
done
kubectl wait --for=condition=Accepted gatewayclass/agentgateway --timeout=2m
log "agentgateway ${VERSION} installed"
