import httpx

from mcp_server.creds import VaultDbCreds


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def make(tmp_path, clock):
    token = tmp_path / "token"
    token.write_text("sa-jwt\n")
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path == "/v1/auth/kubernetes/login":
            assert request.content == b'{"role":"mcp-server","jwt":"sa-jwt"}'
            return httpx.Response(200, json={"auth": {"client_token": "vt"}})
        assert request.headers["x-vault-token"] == "vt"
        n = calls.count("/v1/database/creds/mcp-orders")
        return httpx.Response(
            200,
            json={
                "lease_id": f"database/creds/mcp-orders/{n}",
                "lease_duration": 600,
                "data": {"username": f"v-user-{n}", "password": "pw"},
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://vault")
    creds = VaultDbCreds(
        "http://vault",
        "mcp-server",
        "database/creds/mcp-orders",
        str(token),
        client=client,
        clock=clock,
    )
    return creds, calls


def test_cached_until_80_percent_of_lease(tmp_path):
    clock = Clock()
    creds, calls = make(tmp_path, clock)
    assert creds.get().username == "v-user-1"
    clock.now = 479
    assert creds.get().username == "v-user-1"
    clock.now = 480
    assert creds.get().username == "v-user-2"
    assert calls.count("/v1/auth/kubernetes/login") == 2


def test_invalidate_only_drops_matching_user(tmp_path):
    creds, _ = make(tmp_path, Clock())
    first = creds.get().username
    creds.invalidate("someone-else")
    assert creds.get().username == first
    creds.invalidate(first)
    assert creds.get().username == "v-user-2"
