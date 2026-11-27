#!/bin/bash
# Admin UI login for the standalone gateway: use AGW_UI_PASSWORD from .env, or generate one and save it
# there (.env is git-ignored). Only the apr1 hash goes into the cluster, as Secret
# agentgateway/agentgateway-ui-htpasswd. The password reaches openssl and kubectl on stdin, never on a
# command line. Safe to re-run.
#
# Usage: scripts/ui-password.sh
set -euo pipefail
# shellcheck source=scripts/lib.sh
source "$(dirname "$0")/lib.sh"

NS="agentgateway"
USER_NAME="${AGW_UI_USER:-admin}"
PASSWORD="${AGW_UI_PASSWORD:-}"

[ -f .env ] || cp .env.template .env
if [ -z "${PASSWORD}" ]; then
  PASSWORD="$(openssl rand -base64 18 | tr -d '/+=\n')"
  # printf is a shell builtin, so the password never appears in a process argument list
  mkdir -p .tmp
  tmp="$(mktemp .tmp/env.XXXXXX)"
  { grep -Ev '^(export )?AGW_UI_PASSWORD=' .env || true; printf 'export AGW_UI_PASSWORD=%s\n' "${PASSWORD}"; } > "${tmp}"
  chmod 600 "${tmp}"
  mv "${tmp}" .env
  log "Generated an admin UI password and saved it to .env (AGW_UI_PASSWORD)"
fi

chmod 600 .env
kubectl create namespace "${NS}" --dry-run=client -o yaml | kubectl apply -f - >/dev/null
# apr1 hashes are salted: reuse the stored salt so an unchanged password gives the same Secret (no restart)
current="$(kubectl get secret agentgateway-ui-htpasswd -n "${NS}" -o jsonpath='{.data.\.htaccess}' 2>/dev/null \
  | base64 -d 2>/dev/null || true)"
salt="$(printf '%s' "${current}" | cut -d'$' -f3)"
if [ -n "${salt}" ] && [ "${current%%:*}" = "${USER_NAME}" ]; then
  hash="$(printf '%s' "${PASSWORD}" | openssl passwd -apr1 -salt "${salt}" -stdin)"
else
  hash="$(printf '%s' "${PASSWORD}" | openssl passwd -apr1 -stdin)"
fi
if [ "$(printf '%s\n' "${current}")" = "$(printf '%s:%s\n' "${USER_NAME}" "${hash}")" ]; then
  log "Secret ${NS}/agentgateway-ui-htpasswd is up to date for user ${USER_NAME}"
else
  printf '%s:%s\n' "${USER_NAME}" "${hash}" \
    | kubectl create secret generic agentgateway-ui-htpasswd -n "${NS}" --from-file=.htaccess=/dev/stdin \
      --dry-run=client -o yaml | kubectl apply -f - >/dev/null
  log "Secret ${NS}/agentgateway-ui-htpasswd holds the hash for user ${USER_NAME}"
fi

# The gateway reads the hash at start-up: roll it only if the Secret changed (no-op otherwise)
[ "${NO_RESTART:-}" = "1" ] || scripts/restart-standalone.sh
