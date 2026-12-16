"""LLM call: an agent calls Claude Haiku through agentgateway with only its Vault JWT."""

from diagrams.k8s.compute import Pod
from diagrams.onprem.network import Internet
from diagrams.onprem.security import Vault
from sequence import render

ACTORS = {
    "app": "llm-agent pod",
    "vault": "Vault",
    "gw": "agentgateway",
    "api": "Anthropic API",
}

ICONS = {"app": Pod, "vault": Vault, "gw": Pod, "api": Internet}

PHASES = [
    (
        "1. The Vault Agent sidecar exchanges the pod's ServiceAccount token for a JWT",
        [
            (
                "call",
                "app",
                "vault",
                "sidecar: POST auth/kubernetes/login (role = llm-agent)",
            ),
            ("call", "app", "vault", "sidecar: GET identity/oidc/token/mcp-gateway"),
            (
                "reply",
                "vault",
                "app",
                "JWT: agent = llm-agent, role = llm, 15 min\n-> /vault/secrets/jwt",
            ),
        ],
    ),
    (
        "2. The gateway checks the JWT and the role",
        [
            ("call", "app", "gw", "POST /v1/messages, Bearer <JWT>"),
            ("note", "gw", "jwtAuth: issuer, audience\nauthorization: role == llm"),
        ],
    ),
    (
        "3. The gateway swaps the JWT for the API key",
        [
            (
                "note",
                "gw",
                "Drop Authorization, add x-api-key\n(Secret); model claude-haiku-5-5 only",
            ),
            ("call", "gw", "api", "POST /v1/messages"),
            ("reply", "api", "gw", "message, usage"),
            ("reply", "gw", "app", "Haiku reply (access log: agent, model, tokens)"),
        ],
    ),
]

render(ACTORS, ICONS, PHASES, "llm-flow.png")
