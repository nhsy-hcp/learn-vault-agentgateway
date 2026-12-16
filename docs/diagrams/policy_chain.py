"""What agentgateway does with each MCP request, in order, with each denial (k8s/gateway/config.yaml)."""

from diagrams.k8s.compute import Pod
from diagrams.onprem.security import Vault
from sequence import render

ACTORS = {
    "agent": "Agent pod",
    "gw": "agentgateway",
    "vault": "Vault",
    "mcp": "orders MCP server",
}

ICONS = {"agent": Pod, "gw": Pod, "vault": Vault, "mcp": Pod}

PHASES = [
    (
        "1. mcp.policies.jwtAuth (strict)",
        [
            (
                "call",
                "agent",
                "gw",
                "POST /orders/mcp, Bearer JWT, Mcp-Method, Mcp-Name",
            ),
            ("call", "gw", "vault", "JWKS (loaded at start-up)"),
            ("note", "gw", "iss, aud mcp-gateway,\nexp, signature"),
            ("reply", "gw", "agent", "401 if missing, forged, expired or wrong aud"),
        ],
    ),
    (
        "2. mcp.policies.mcpAuthorization",
        [
            (
                "note",
                "gw",
                "list, get, whoami: operator, reader\ncancel_order: role operator",
            ),
            ("reply", "gw", "agent", "tools/list: denied tools hidden"),
            ("reply", "gw", "agent", "tools/call denied: HTTP 400, -32602"),
        ],
    ),
    (
        "3. mcp.policies.mcpGuardrails (tools/call request)",
        [
            ("note", "gw", "list_orders limit > 50\n= bulk export"),
            ("reply", "gw", "agent", "HTTP 200, isError: true, guardrail message"),
        ],
    ),
    (
        "4. mcp.policies.backendAuth.passthrough",
        [
            ("call", "gw", "mcp", "allowed request with the same JWT"),
            ("note", "mcp", "Re-verify JWT,\nrun the tool"),
            ("reply", "mcp", "gw", "tool result"),
            ("reply", "gw", "agent", "result"),
        ],
    ),
]

render(ACTORS, ICONS, PHASES, "policy-chain.png")
