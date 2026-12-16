"""Terraform MCP call: infra-agent uses HashiCorp's Terraform MCP server through /terraform/mcp."""

from diagrams.k8s.compute import Pod
from diagrams.onprem.network import Internet
from diagrams.onprem.security import Vault
from sequence import render

ACTORS = {
    "app": "infra-agent pod",
    "vault": "Vault",
    "gw": "agentgateway",
    "tf": "Terraform MCP server",
    "reg": "registry.terraform.io",
}

ICONS = {"app": Pod, "vault": Vault, "gw": Pod, "tf": Pod, "reg": Internet}

PHASES = [
    (
        "1. The Vault Agent sidecar exchanges the pod's ServiceAccount token for a JWT",
        [
            (
                "call",
                "app",
                "vault",
                "sidecar: POST auth/kubernetes/login (role = infra-agent)",
            ),
            ("call", "app", "vault", "sidecar: GET identity/oidc/token/mcp-gateway"),
            (
                "reply",
                "vault",
                "app",
                "JWT: agent = infra-agent, role = infra, 15 min\n-> /vault/secrets/jwt",
            ),
        ],
    ),
    (
        "2. The gateway checks the JWT, the tool and the provider",
        [
            ("call", "app", "gw", "POST /terraform/mcp, Bearer <JWT>, tools/call"),
            (
                "note",
                "gw",
                "jwtAuth; mcpAuthorization: role infra\nguardrail: namespace hashicorp only",
            ),
        ],
    ),
    (
        "3. No credential upstream; the server asks the public registry",
        [
            ("note", "gw", "Drop Authorization, TFE_TOKEN,\nTFE_ADDRESS and Origin"),
            ("call", "gw", "tf", "POST /mcp (MCP 2025-11-25)"),
            ("call", "tf", "reg", "GET provider versions (HTTPS)"),
            ("reply", "reg", "tf", "versions"),
            ("reply", "tf", "gw", "tool result"),
            ("reply", "gw", "app", "latest version (access log: agent, tool)"),
        ],
    ),
]

render(ACTORS, ICONS, PHASES, "terraform-flow.png")
