#!/bin/bash
# Enable the stdout file audit device (once). Safe to re-run.
#
# Usage: scripts/config-vault.sh
set -euo pipefail
# shellcheck source=scripts/lib.sh
source "$(dirname "$0")/lib.sh"

VAULT_TOKEN="$(root_token)"
export VAULT_TOKEN

if vault_cmd audit list -format=json | jq -e 'has("audit_stdout/")' >/dev/null; then
  log "Audit device audit_stdout/ already enabled"
else
  vault_cmd audit enable -path=audit_stdout file file_path=stdout
fi
