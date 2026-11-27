#!/bin/bash
# Initialise Vault once (Shamir 5 shares / threshold 3) and save the keys and root token to the
# git-ignored vault-init.json (scripts read the token from there). Asks before re-initialising.
#
# Usage: scripts/init-vault.sh
set -euo pipefail
# shellcheck source=scripts/lib.sh
source "$(dirname "$0")/lib.sh"

if [ ! -f .env ]; then
  cp .env.template .env
  log ".env created from .env.template"
fi

# The pod is Running before the listener accepts connections: wait until `vault status` answers
# (exit 0 unsealed, 2 sealed; 1 means it could not connect)
initialized=""
for i in $(seq 1 30); do
  rc=0
  status="$(vault_cmd_notoken status -format=json 2>/dev/null)" || rc=$?
  if [ "${rc}" -ne 1 ] && [ -n "${status}" ]; then
    initialized="$(jq -r '.initialized' <<<"${status}")"
    break
  fi
  echo "  Attempt ${i}/30 - waiting for the Vault listener..."
  sleep 2
done
[ -n "${initialized}" ] || { err "Vault did not answer vault status"; exit 1; }

if [ -f "${INIT_FILE}" ] || [ "${initialized}" = "true" ]; then
  echo "Vault is already initialised (initialized=${initialized:-unknown}, ${INIT_FILE} present: $([ -f "${INIT_FILE}" ] && echo yes || echo no))."
  if [ "${initialized}" = "true" ] && [ -f "${INIT_FILE}" ]; then
    echo "Nothing to do. To start over, delete the cluster with 'task clean'."
    exit 0
  fi
  if [ "${initialized}" = "true" ]; then
    err "Vault is initialised but ${INIT_FILE} is missing; the keys are lost. Run 'task clean' to start over."
    exit 1
  fi
  read -r -p "Overwrite ${INIT_FILE} and initialise again? (y/N): " reply
  if ! echo "${reply}" | grep -qi '^y$'; then
    echo "Initialisation cancelled."
    exit 1
  fi
fi

log "Initialising Vault"
mkdir -p .tmp
tmp_file="$(mktemp .tmp/vault-init.XXXXXX)"
trap 'rm -f "${tmp_file}"' EXIT
vault_cmd_notoken operator init -key-shares=5 -key-threshold=3 -format=json > "${tmp_file}"
mv "${tmp_file}" "${INIT_FILE}"
chmod 600 "${INIT_FILE}"
log "Keys saved to ${INIT_FILE} (git-ignored)"
