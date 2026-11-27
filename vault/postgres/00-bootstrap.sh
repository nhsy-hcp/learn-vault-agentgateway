#!/bin/bash
# docker-entrypoint-initdb.d hook: run the bootstrap SQL. The SQL reads the vault_admin bootstrap
# password from the environment (\getenv), so it is neither in the repo nor on a command line.
set -euo pipefail

: "${VAULT_ADMIN_PASSWORD:?missing}"
psql -v ON_ERROR_STOP=1 \
  --username "${POSTGRES_USER}" \
  --dbname postgres \
  -f /bootstrap/postgres-bootstrap.sql
