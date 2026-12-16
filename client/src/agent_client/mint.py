"""Exchange a Kubernetes ServiceAccount token for a Vault identity JWT for agentgateway.

1. Get the agent's ServiceAccount token (aud=vault): inside an agent pod from the projected file
   SA_TOKEN_FILE; on the laptop via `kubectl create token <agent> -n agents` (TokenRequest API).
2. Log in to Vault Kubernetes auth (role = agent name); Vault reviews the token with the API server.
3. Read identity/oidc/token/<role>: a short-lived JWT (iss = in-cluster Vault issuer, aud =
   mcp-gateway) carrying agent, role and k8s_namespace claims.

No static credential is stored anywhere. Vault is reached at LAB_VAULT_ADDR
(default http://127.0.0.1:8200; agent pods set the in-cluster address).

In the agent pods a Vault Agent sidecar does steps 2-3 itself and keeps the mcp-gateway JWT in
JWT_FILE; agent_token() uses that file and falls back to the exchange above.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import httpx

DEFAULT_VAULT_ADDR = "http://127.0.0.1:8200"
AGENTS_NAMESPACE = "agents"
SA_AUDIENCE = "vault"
GATEWAY_ROLE = "mcp-gateway"
# A sidecar-rendered JWT closer than this to its expiry is not used
MIN_REMAINING_SECONDS = 30


def vault_addr() -> str:
    return os.environ.get("LAB_VAULT_ADDR", DEFAULT_VAULT_ADDR).rstrip("/")


def service_account_token(agent: str) -> str:
    """The agent's ServiceAccount JWT: projected file in a pod, TokenRequest on the laptop."""
    token_file = os.environ.get("SA_TOKEN_FILE")
    if token_file:
        return Path(token_file).read_text().strip()
    kubectl = shutil.which("kubectl")
    if kubectl is None:
        raise FileNotFoundError("kubectl not found and SA_TOKEN_FILE not set")
    out = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [
            kubectl,
            "create",
            "token",
            agent,
            "-n",
            AGENTS_NAMESPACE,
            "--audience",
            SA_AUDIENCE,
            "--duration",
            "10m",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return out.stdout.strip()


def login(client: httpx.Client, agent: str, sa_jwt: str) -> str:
    """Vault Kubernetes auth login; returns a Vault token."""
    resp = client.post("/v1/auth/kubernetes/login", json={"role": agent, "jwt": sa_jwt})
    resp.raise_for_status()
    return resp.json()["auth"]["client_token"]


def token_from_file(agent: str, role: str = GATEWAY_ROLE) -> str | None:
    """The sidecar's JWT from JWT_FILE, if it is this pod's agent and role and not about to expire."""
    path = os.environ.get("JWT_FILE")
    # The sidecar logs in as the pod's own ServiceAccount (AGENT) and renders the mcp-gateway role only
    if not path or role != GATEWAY_ROLE or agent != os.environ.get("AGENT"):
        return None
    try:
        token = Path(path).read_text().strip()
        exp = decode_claims(token)["exp"]
    except (OSError, ValueError, IndexError, KeyError, TypeError):
        return None
    if isinstance(exp, bool) or not isinstance(exp, int | float):
        return None
    if exp - time.time() < MIN_REMAINING_SECONDS:
        return None
    return token


def agent_token(agent: str, role: str = GATEWAY_ROLE) -> tuple[str, str]:
    """Return (JWT, source): the sidecar's file ("file") if usable, else a fresh exchange ("vault")."""
    token = token_from_file(agent, role)
    if token:
        return token, "file"
    return mint(agent, role), "vault"


def mint(agent: str, role: str = GATEWAY_ROLE, client: httpx.Client | None = None) -> str:
    """Return a signed JWT for `agent` from Vault OIDC role `role`."""
    own = client is None
    client = client or httpx.Client(base_url=vault_addr(), timeout=10)
    try:
        vault_token = login(client, agent, service_account_token(agent))
        resp = client.get(f"/v1/identity/oidc/token/{role}", headers={"X-Vault-Token": vault_token})
        resp.raise_for_status()
        return resp.json()["data"]["token"]
    finally:
        if own:
            client.close()


def _b64url_decode(part: str) -> bytes:
    return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))


def decode_claims(token: str) -> dict:
    """Decode the JWT payload without verifying it (display only)."""
    return json.loads(_b64url_decode(token.split(".")[1]))


def forge(token: str, **claims: object) -> str:
    """Return the token with payload claims replaced but the original signature kept."""
    header, _, signature = token.split(".")
    payload = decode_claims(token) | claims
    body = base64.urlsafe_b64encode(json.dumps(payload).encode()).rstrip(b"=").decode()
    return f"{header}.{body}.{signature}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--agent", default=os.environ.get("AGENT", "reporting-agent"))
    parser.add_argument("--role", default="mcp-gateway", help="Vault identity OIDC role")
    parser.add_argument("--claims", action="store_true", help="print decoded claims as well")
    args = parser.parse_args(argv)
    try:
        token = mint(args.agent, args.role)
    except (FileNotFoundError, subprocess.CalledProcessError, httpx.HTTPError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    if args.claims:
        print(json.dumps(decode_claims(token), indent=2), file=sys.stderr)
    print(token)
    return 0


if __name__ == "__main__":
    sys.exit(main())
