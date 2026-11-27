"""High-level view of the lab's components on k3d; the flows are in the other diagrams."""

from common import (
    GREY,
    client_ns,
    data_ns,
    diagram,
    gateway_ns,
    group,
    hidden,
    icon,
    same_rank,
    server_ns,
    vault_ns,
)
from diagrams.k8s.compute import Pod
from diagrams.k8s.controlplane import APIServer
from diagrams.onprem.database import PostgreSQL
from diagrams.onprem.security import Vault

W = "2.0"  # one width for every node, so the one-node frames line up in a grid

# Request path on the top row, the services it depends on below it
with diagram("architecture", direction="TB", nodesep="0.5", ranksep="0.6", dpi="100"):
    with group("k3d cluster", GREY, "white"):
        with client_ns("agents"):
            agents = icon(
                Pod,
                "agent pods",
                "orders (operator)\nreporting (reader)\nllm (llm)",
                width=W,
            )
        with gateway_ns():
            gateway = icon(
                Pod,
                "agentgateway",
                "controller mode (optional)\nMCP: JWT, RBAC, guardrail",
                width=W,
            )
        with gateway_ns("agentgateway"):
            standalone = icon(
                Pod,
                "agentgateway",
                "standalone mode: LLM, MCP\nfull admin UI (task ui)",
                width=W,
            )
        with server_ns("mcp"):
            server = icon(
                Pod, "orders MCP server", "list, get, cancel\nwhoami", width=W
            )
        with vault_ns("vault"):
            vault = icon(
                Vault,
                "HashiCorp Vault",
                "auth/kubernetes\nidentity/oidc, database/",
                width=W,
            )
        with group("kube-system", GREY, "white"):
            api = icon(
                APIServer, "Kubernetes API", "TokenReview\nSA token issuer", width=W
            )
        with data_ns():
            pg = icon(
                PostgreSQL, "PostgreSQL", "database orders\ndynamic v- users", width=W
            )

    same_rank(agents, gateway, server)
    same_rank(vault, api, pg)

    # Invisible edges only set the layout
    hidden(agents, gateway, weight="0")
    hidden(gateway, server, weight="0")
    hidden(agents, vault)
    hidden(gateway, api)
    hidden(gateway, standalone)
    hidden(server, pg)
