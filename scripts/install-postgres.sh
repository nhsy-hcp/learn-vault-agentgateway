#!/bin/bash
# Deploy PostgreSQL 16 into namespace postgres: random credentials Secret (created once),
# bootstrap ConfigMap (database orders), PVC, Service, Deployment and NetworkPolicy. Safe to re-run.
#
# Usage: scripts/install-postgres.sh
set -euo pipefail
# shellcheck source=scripts/lib.sh
source "$(dirname "$0")/lib.sh"

NS="postgres"
DIR="vault/postgres"

kubectl create namespace "${NS}" --dry-run=client -o yaml | kubectl apply -f - >/dev/null

# Generated once and never printed. vault_admin's password is rotated by Vault (rotate-root) later, so
# only Vault knows it; the postgres superuser's is used only during init, then removed by the
# bootstrap SQL (PASSWORD NULL), so the superuser works only via kubectl exec inside the pod.
if kubectl get secret postgres-credentials -n "${NS}" >/dev/null 2>&1; then
  log "Secret postgres-credentials already exists"
else
  kubectl create secret generic postgres-credentials -n "${NS}" \
    --from-file=postgres-password=<(openssl rand -hex 24 | tr -d '\n') \
    --from-file=vault-admin-password=<(openssl rand -hex 24 | tr -d '\n') >/dev/null
  log "Created Secret postgres-credentials (random passwords)"
fi

kubectl create configmap postgres-bootstrap -n "${NS}" \
  --from-file="${DIR}/00-bootstrap.sh" \
  --from-file="${DIR}/postgres-bootstrap.sql" \
  --dry-run=client -o yaml | kubectl apply -f - >/dev/null

kubectl apply -f "${DIR}/postgres.yaml"
kubectl rollout status deploy/postgres -n "${NS}" --timeout=5m

# The entrypoint restarts the server once after the init scripts; wait until orders is reachable
for i in $(seq 1 30); do
  kubectl exec deploy/postgres -n "${NS}" -- psql -h 127.0.0.1 -U postgres -d orders -Atc \
    'SELECT count(*) FROM orders.items' >/dev/null 2>&1 && break
  [ "${i}" -eq 30 ] && { err "database orders not reachable"; exit 1; }
  sleep 2
done
log "Database orders ready ($(kubectl exec deploy/postgres -n "${NS}" -- psql -U postgres -d orders \
  -Atc 'SELECT count(*) FROM orders.items') orders)"
