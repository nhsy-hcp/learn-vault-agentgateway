from contextlib import contextmanager

import psycopg
import pytest

from mcp_server.creds import DbCreds
from mcp_server.store import PostgresStore


class FakeCreds:
    def __init__(self) -> None:
        self.users = ["v-old", "v-new"]
        self.invalidated: list[str] = []

    def get(self) -> DbCreds:
        return DbCreds(self.users[0], "pw", "lease", 1e9)

    def invalidate(self, username: str) -> None:
        self.invalidated.append(username)
        self.users.pop(0)


class FakeConn:
    def __init__(self, user: str) -> None:
        self.user = user

    def execute(self, sql, params):
        return self

    def fetchone(self):
        return (self.user,)


def patch_connect(monkeypatch, fail_users: set[str], message: str):
    @contextmanager
    def connect(**kwargs):
        if kwargs["user"] in fail_users:
            raise psycopg.OperationalError(message)
        yield FakeConn(kwargs["user"])

    monkeypatch.setattr(psycopg, "connect", connect)


def test_revoked_user_is_replaced_once(monkeypatch):
    creds = FakeCreds()
    patch_connect(monkeypatch, {"v-old"}, 'password authentication failed for user "v-old"')
    assert PostgresStore(creds, "db", "orders").current_user() == "v-new"
    assert creds.invalidated == ["v-old"]


def test_other_errors_are_not_retried(monkeypatch):
    creds = FakeCreds()
    patch_connect(monkeypatch, {"v-old"}, "could not connect to server")
    with pytest.raises(psycopg.OperationalError):
        PostgresStore(creds, "db", "orders").current_user()
    assert creds.invalidated == []
