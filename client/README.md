# agent-client

Demo agents for the lab. `agent_client.mint` exchanges the agent's Kubernetes ServiceAccount token
for a Vault identity JWT (Kubernetes auth, then `identity/oidc/token/mcp-gateway`);
`agent_client.client` (`agent-client`) calls MCP tools through agentgateway with it. In the agent pods a
Vault Agent sidecar does that exchange and writes the JWT to `JWT_FILE` (`/vault/secrets/jwt`); the CLIs
use the file and fall back to `mint` when it is missing or about to expire. The same image
runs in the agent pods (`localhost/mcp-agent:local`), where `AGENT_LOG_FILE` sends one JSON line per
step to the pod's log (`task logs:agents`). See the repository README.
