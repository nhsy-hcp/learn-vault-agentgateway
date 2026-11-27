# The MCP server may only read its own dynamic PostgreSQL credentials.
path "database/creds/mcp-orders" {
  capabilities = ["read"]
}
