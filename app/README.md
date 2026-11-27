# mcp-server

Orders MCP server for the lab: tools `list_orders`, `get_order`, `cancel_order` and `whoami` over PostgreSQL,
streamable HTTP on `:8000/mcp`, MCP 2026-07-28 (stateless) plus the 2025-11-25 handshake for older clients.

It holds no static credential:

- Every request must carry the Vault identity JWT that agentgateway passes through; the server verifies it against
  Vault's JWKS (`JWT_ISSUER`, `JWT_AUDIENCE`, `JWKS_URL`).
- Its PostgreSQL user comes from Vault (`DB_CREDS_PATH`), fetched with the pod's projected ServiceAccount token
  (`SA_TOKEN_FILE`, Kubernetes auth role `VAULT_AUTH_ROLE`). Without `DB_HOST` it uses an in-memory store.
