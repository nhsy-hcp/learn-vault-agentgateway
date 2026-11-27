"""Server side: the MCP server's own short-lived, least-privileged PostgreSQL user, straight from Vault."""

from diagrams.k8s.compute import Pod
from diagrams.onprem.database import PostgreSQL
from diagrams.onprem.security import Vault
from sequence import render

# Three neighbouring lifelines keep almost every arrow short; the TokenReview is a note on Vault
ACTORS = {
    "mcp": "orders MCP server",
    "vault": "Vault",
    "pg": "PostgreSQL",
}

ICONS = {"mcp": Pod, "vault": Vault, "pg": PostgreSQL}

PHASES = [
    (
        "1. Server logs in with its ServiceAccount",
        [
            ("note", "mcp", "Read projected SA token\n(aud = vault, 10 min)"),
            ("call", "mcp", "vault", "POST auth/kubernetes/login (role = mcp-server)"),
            (
                "note",
                "vault",
                "TokenReview with the\nKubernetes API: orders-mcp/mcp-server",
            ),
            ("reply", "vault", "mcp", "Vault token, policy mcp-server"),
        ],
    ),
    (
        "2. Vault creates a database user for it",
        [
            ("call", "mcp", "vault", "GET database/creds/mcp-orders"),
            ("call", "vault", "pg", "CREATE ROLE v-… VALID UNTIL … IN ROLE mcp_orders"),
            ("reply", "vault", "mcp", "username, password, lease (10 min, max 30)"),
            ("note", "mcp", "Cache until 80 %\nof the lease"),
        ],
    ),
    (
        "3. Tools query as that user",
        [
            ("call", "mcp", "pg", "SELECT / UPDATE status on orders.items as v-…"),
            ("note", "pg", "No grant on payments.*,\nno DELETE"),
        ],
    ),
    (
        "4. Revoke or expiry",
        [
            ("call", "vault", "pg", "lease revoke: end sessions, DROP ROLE v-…"),
            ("call", "mcp", "pg", "next login as v-… fails"),
            ("note", "mcp", "Drop cached creds,\nfetch a new user once"),
        ],
    ),
]

render(ACTORS, ICONS, PHASES, "dynamic-db.png")
