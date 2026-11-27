"""Dynamic PostgreSQL credentials from Vault, fetched with the pod's own ServiceAccount token.

No Vault Proxy and no stored secret: the server reads its projected ServiceAccount token
(aud=vault), logs in to Vault Kubernetes auth, reads database/creds/<role> and caches the result
until 80 % of the lease has passed. `invalidate()` forces a fresh user, e.g. after the lease was
revoked and PostgreSQL rejects the login.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import httpx

log = logging.getLogger("mcp_server.creds")
REFRESH_AT = 0.8


@dataclass(frozen=True)
class DbCreds:
    username: str
    password: str
    lease_id: str
    expires_at: float


class VaultDbCreds:
    def __init__(
        self,
        vault_addr: str,
        auth_role: str,
        creds_path: str,
        token_file: str,
        client: httpx.Client | None = None,
        clock=time.monotonic,
    ) -> None:
        self.auth_role = auth_role
        self.creds_path = creds_path.strip("/")
        self.token_file = Path(token_file)
        self.client = client or httpx.Client(base_url=vault_addr.rstrip("/"), timeout=10)
        self.clock = clock
        self._lock = threading.Lock()
        self._creds: DbCreds | None = None

    def _login(self) -> str:
        jwt = self.token_file.read_text().strip()
        resp = self.client.post(
            "/v1/auth/kubernetes/login", json={"role": self.auth_role, "jwt": jwt}
        )
        resp.raise_for_status()
        return resp.json()["auth"]["client_token"]

    def _fetch(self) -> DbCreds:
        vault_token = self._login()
        resp = self.client.get(f"/v1/{self.creds_path}", headers={"X-Vault-Token": vault_token})
        resp.raise_for_status()
        body = resp.json()
        lease = float(body["lease_duration"])
        creds = DbCreds(
            username=body["data"]["username"],
            password=body["data"]["password"],
            lease_id=body["lease_id"],
            expires_at=self.clock() + lease * REFRESH_AT,
        )
        log.info("creds_acquired user=%s lease_seconds=%d", creds.username, lease)
        return creds

    def get(self) -> DbCreds:
        with self._lock:
            if self._creds is None or self.clock() >= self._creds.expires_at:
                self._creds = self._fetch()
            return self._creds

    def invalidate(self, username: str) -> None:
        """Drop the cached user if it is still `username` (another thread may have replaced it)."""
        with self._lock:
            if self._creds is not None and self._creds.username == username:
                log.warning("creds_invalidated user=%s", username)
                self._creds = None
