# Agents may only mint identity tokens from the three demo OIDC roles.
path "identity/oidc/token/mcp-gateway" {
  capabilities = ["read"]
}

path "identity/oidc/token/mcp-gateway-short" {
  capabilities = ["read"]
}

path "identity/oidc/token/other-service" {
  capabilities = ["read"]
}
