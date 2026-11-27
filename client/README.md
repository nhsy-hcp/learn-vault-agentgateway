# agent-client

Demo agents for the lab. `agent_client.mint` exchanges the agent's Kubernetes ServiceAccount token
for a Vault identity JWT (Kubernetes auth, then `identity/oidc/token/mcp-gateway`);
`agent_client.client` (`agent-client`) calls MCP tools through agentgateway with it. The same image
runs in the agent pods (`localhost/mcp-agent:local`). See the repository README.
