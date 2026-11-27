"""Data access for the orders tools: PostgreSQL with Vault dynamic users, or an in-memory fake."""

from __future__ import annotations

import logging
from typing import Any, Protocol

import psycopg

from mcp_server.creds import VaultDbCreds

log = logging.getLogger("mcp_server.store")

Order = dict[str, Any]
COLUMNS = ("id", "customer", "status", "total_pence", "cancelled_by")
# Constant SQL only; every value is a bound parameter
SELECT = "SELECT id, customer, status, total_pence, cancelled_by FROM orders.items"
CANCEL = (
    "UPDATE orders.items SET status = 'cancelled', cancelled_by = %s "
    "WHERE id = %s AND status = 'pending' "
    "RETURNING id, customer, status, total_pence, cancelled_by"
)


class OrderNotCancellable(Exception):
    """The order does not exist or is not pending."""


class Store(Protocol):
    def list_orders(self, status: str | None, limit: int) -> list[Order]: ...

    def get_order(self, order_id: int) -> Order | None: ...

    def cancel_order(self, order_id: int, cancelled_by: str) -> Order: ...

    def current_user(self) -> str: ...


def _order(row: tuple) -> Order:
    return dict(zip(COLUMNS, row, strict=True))


class PostgresStore:
    """Short connections as the current Vault-issued user; retried once with a new user."""

    def __init__(self, creds: VaultDbCreds, host: str, dbname: str) -> None:
        self.creds = creds
        self.host = host
        self.dbname = dbname

    def _run(self, sql: str, params: tuple = (), fetch: str = "all"):
        for attempt in (1, 2):
            c = self.creds.get()
            try:
                with psycopg.connect(
                    host=self.host,
                    dbname=self.dbname,
                    user=c.username,
                    password=c.password,
                    connect_timeout=5,
                    autocommit=True,
                ) as conn:
                    cur = conn.execute(sql, params)
                    return cur.fetchone() if fetch == "one" else cur.fetchall()
            except psycopg.OperationalError as exc:
                # A revoked or expired lease: the user is gone, so the login fails. Drop it and
                # retry once with a fresh user from Vault.
                if attempt == 1 and "authentication failed" in str(exc):
                    log.warning("db_login_failed user=%s: retrying with new creds", c.username)
                    self.creds.invalidate(c.username)
                    continue
                raise
        raise AssertionError("unreachable")

    def list_orders(self, status: str | None, limit: int) -> list[Order]:
        if status:
            rows = self._run(SELECT + " WHERE status = %s ORDER BY id LIMIT %s", (status, limit))
        else:
            rows = self._run(SELECT + " ORDER BY id LIMIT %s", (limit,))
        return [_order(row) for row in rows]

    def get_order(self, order_id: int) -> Order | None:
        row = self._run(SELECT + " WHERE id = %s", (order_id,), fetch="one")
        return _order(row) if row else None

    def cancel_order(self, order_id: int, cancelled_by: str) -> Order:
        row = self._run(CANCEL, (cancelled_by, order_id), fetch="one")
        if row is None:
            raise OrderNotCancellable(f"order {order_id} does not exist or is not pending")
        return _order(row)

    def current_user(self) -> str:
        return str(self._run("SELECT current_user", fetch="one")[0])


class MemoryStore:
    """Fake for unit tests and running the server without a database."""

    def __init__(self) -> None:
        self.orders: dict[int, Order] = {
            1: _order((1, "acme-ltd", "pending", 4200, None)),
            2: _order((2, "globex", "shipped", 1999, None)),
        }

    def list_orders(self, status: str | None, limit: int) -> list[Order]:
        rows = [o for o in self.orders.values() if status in (None, o["status"])]
        return [dict(o) for o in rows[:limit]]

    def get_order(self, order_id: int) -> Order | None:
        order = self.orders.get(order_id)
        return dict(order) if order else None

    def cancel_order(self, order_id: int, cancelled_by: str) -> Order:
        order = self.orders.get(order_id)
        if order is None or order["status"] != "pending":
            raise OrderNotCancellable(f"order {order_id} does not exist or is not pending")
        order.update(status="cancelled", cancelled_by=cancelled_by)
        return dict(order)

    def current_user(self) -> str:
        return "memory"
