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

# Three rows: callers on top, the MCP servers in the middle, the services they depend on below
with diagram("architecture", direction="TB", nodesep="0.5", ranksep="0.6", dpi="100"):
    with group("k3d cluster", GREY, "white"):
        with client_ns("agents"):
            agents = icon(
                Pod,
                "agent pods",
                "orders, reporting, llm, infra\nroles operator, reader, llm, infra\nVault Agent sidecar each",
                width=W,
            )
        with gateway_ns():
            gateway = icon(
                Pod,
                "agentgateway",
                "/orders/mcp, /terraform/mcp\nLLM, admin UI (standalone)",
                width=W,
            )
        with server_ns("orders-mcp"):
            server = icon(
                Pod, "orders MCP server", "list, get, cancel\nwhoami", width=W
            )
        with server_ns("terraform-mcp"):
            terraform = icon(
                Pod,
                "Terraform MCP server",
                "public registry tools\nno credential",
                width=W,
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

    same_rank(agents, gateway)
    same_rank(server, terraform)
    same_rank(vault, api, pg)

    # Invisible edges only set the layout: the two top rows stack in two columns, centred over the three
    # services (each middle node sits between two of them)
    hidden(agents, gateway, weight="0")
    hidden(server, terraform, weight="0")
    hidden(agents, server, weight="10")
    hidden(gateway, terraform, weight="10")
    hidden(server, vault)
    hidden(server, api)
    hidden(terraform, api)
    hidden(terraform, pg)
