"""Agent token exchange and MCP call as a sequence diagram (docs/walkthrough.md)."""

from diagrams.k8s.compute import Pod
from diagrams.k8s.controlplane import APIServer
from diagrams.onprem.security import Vault
from sequence import render

ACTORS = {
    "app": "Agent pod",
    "k8s": "Kubernetes API",
    "vault": "Vault",
    "gw": "agentgateway",
    "mcp": "orders MCP server",
}

# Official icons bundled with the diagrams library
ICONS = {
    "app": Pod,
    "k8s": APIServer,
    "vault": Vault,
    "gw": Pod,
    "mcp": Pod,
}

PHASES = [
    (
        "1. Pod exchanges its ServiceAccount token at Vault",
        [
            ("note", "app", "Read projected SA token\n(aud = vault, 10 min)"),
            ("call", "app", "vault", "POST auth/kubernetes/login (role = agent)"),
            ("call", "vault", "k8s", "TokenReview"),
            ("reply", "k8s", "vault", "valid, agents/<sa>, pod alive"),
            ("call", "app", "vault", "GET identity/oidc/token/mcp-gateway"),
            ("note", "vault", "Entity metadata role\n+ alias namespace"),
            ("reply", "vault", "app", "JWT: agent, role, aud mcp-gateway, 5 min"),
        ],
    ),
    (
        "2. Gateway authenticates and authorises (MCP spec revision 2026-07-28, stateless)",
        [
            (
                "call",
                "app",
                "gw",
                "server/discover, tools/list, tools/call + Bearer JWT",
            ),
            ("call", "gw", "vault", "JWKS (cached)"),
            ("note", "gw", "iss, aud, exp, signature;\ntool RBAC, guardrail"),
        ],
    ),
    (
        "3. Upstream call with the same JWT",
        [
            ("call", "gw", "mcp", "allowed request, Authorization passed through"),
            ("note", "mcp", "Re-verify JWT\nvia Vault JWKS"),
            ("reply", "mcp", "gw", "tool result"),
            ("reply", "gw", "app", "result, filtered list, -32602 or isError"),
        ],
    ),
]

render(ACTORS, ICONS, PHASES, "token-flow.png")
