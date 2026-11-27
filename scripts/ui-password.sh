#!/bin/bash
# Admin UI credentials: use AGW_UI_PASSWORD from .env, or generate one and save it there (.env is
# git-ignored). Only the apr1 hash goes into the cluster, as Secret agentgateway-ui-htpasswd.
# The password reaches openssl and kubectl on stdin, never on a command line. Safe to re-run.
#
# Usage: scripts/ui-password.sh
set -euo pipefail
# shellcheck source=scripts/lib.sh
source "$(dirname "$0")/lib.sh"

NS="agentgateway-system"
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
hash="$(printf '%s' "${PASSWORD}" | openssl passwd -apr1 -stdin)"
printf '%s:%s\n' "${USER_NAME}" "${hash}" \
  | kubectl create secret generic agentgateway-ui-htpasswd -n "${NS}" --from-file=.htaccess=/dev/stdin \
    --dry-run=client -o yaml | kubectl apply -f - >/dev/null
log "Secret ${NS}/agentgateway-ui-htpasswd holds the hash for user ${USER_NAME}"

# The proxy reads the hash from an env var at start-up: restart it when it is already running
if kubectl get deploy/agentgateway-proxy -n "${NS}" >/dev/null 2>&1; then
  kubectl rollout restart deploy/agentgateway-proxy -n "${NS}" >/dev/null
  kubectl rollout status deploy/agentgateway-proxy -n "${NS}" --timeout=3m >/dev/null
  log "Restarted agentgateway-proxy to load the new login"
fi
