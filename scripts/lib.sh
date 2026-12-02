#!/bin/bash
# Shared helpers, sourced by other scripts (not run directly).
#
# Secrets (root token, unseal keys, ServiceAccount tokens, JWTs) are always passed on stdin, never as
# command-line arguments, so they do not show up in `ps` or in the kubectl exec request URL.
#
# Usage: source "$(dirname "$0")/lib.sh"
set -euo pipefail

VAULT_NS="${VAULT_NS:-vault}"
VAULT_POD="${VAULT_POD:-vault-0}"
INIT_FILE="${INIT_FILE:-vault-init.json}"
# Namespace of the agent pods (their ServiceAccounts are bound to Vault Kubernetes auth roles)
# shellcheck disable=SC2034 # used by scripts that source this file
AGENTS_NS="${AGENTS_NS:-agents}"

log() { printf '==> %s\n' "$*"; }
err() { printf 'ERROR: %s\n' "$*" >&2; }

# Root token from vault-init.json (demo only; production revokes the root token).
root_token() {
  [ -f "${INIT_FILE}" ] || { err "${INIT_FILE} not found - run task init:vault"; return 1; }
  jq -r '.root_token' "${INIT_FILE}"
}

# Inside vault-0: read the token from the first stdin line, then exec vault with the rest of stdin.
# shellcheck disable=SC2016 # expanded by the pod's sh, not here
VAULT_EXEC_WRAPPER='IFS= read -r VAULT_TOKEN; export VAULT_TOKEN; exec vault "$@"'

# Run a vault CLI command inside vault-0 with VAULT_TOKEN (sent on stdin). No other stdin.
vault_cmd() {
  printf '%s\n' "${VAULT_TOKEN:?VAULT_TOKEN must be set}" \
    | kubectl exec -i "${VAULT_POD}" -n "${VAULT_NS}" -- sh -c "${VAULT_EXEC_WRAPPER}" sh "$@"
}

# Like vault_cmd, but forwards the caller's stdin after the token, for `vault ... -` or key=- inputs.
vault_cmd_in() {
  { printf '%s\n' "${VAULT_TOKEN:?VAULT_TOKEN must be set}"; cat; } \
    | kubectl exec -i "${VAULT_POD}" -n "${VAULT_NS}" -- sh -c "${VAULT_EXEC_WRAPPER}" sh "$@"
}

# Run a vault CLI command inside vault-0 without a token (status, init, unseal). Stdin is passed through.
vault_cmd_notoken() {
  kubectl exec -i "${VAULT_POD}" -n "${VAULT_NS}" -- vault "$@"
}

# Wait until `vault status` answers and print its JSON. The pod is Running before the listener accepts
# connections (and right after a cluster start its phase may be stale). Exit 0 is unsealed, 2 sealed, 1 no answer.
wait_vault_status() {
  local i rc status
  for i in $(seq 1 30); do
    rc=0
    status="$(vault_cmd_notoken status -format=json 2>/dev/null </dev/null)" || rc=$?
    if [ "${rc}" -ne 1 ] && [ -n "${status}" ]; then
      printf '%s\n' "${status}"
      return 0
    fi
    echo "  Attempt ${i}/30 - waiting for the Vault listener..." >&2
    sleep 2
  done
  err "Vault did not answer vault status"
  return 1
}
