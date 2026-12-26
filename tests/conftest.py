"""Tests send HTTP requests to two real service processes that share one real PostgreSQL."""

import asyncio
import itertools
import os
import socket
import subprocess
import sys
import time
from collections.abc import AsyncIterator, Iterator
from uuid import uuid4

import asyncpg
import httpx
import pytest
from sqlalchemy.engine import make_url

from app.config import DATABASE_URL

INSTANCES = 2

# A valid UUID that no firm has.
UNKNOWN = "00000000-0000-4000-8000-000000000000"


def dsn(url: str) -> str:
    return url.replace("+asyncpg", "")


async def _run_on_server(sql: str) -> None:
    conn = await asyncpg.connect(dsn(DATABASE_URL))
    try:
        await conn.execute(sql)
    finally:
        await conn.close()


@pytest.fixture(scope="session")
def database_url() -> Iterator[str]:
    """A new database for this run, so the tests never touch development data."""
    name = f"firm_payments_test_{uuid4().hex[:8]}"
    url = make_url(DATABASE_URL).set(database=name).render_as_string(hide_password=False)
    asyncio.run(_run_on_server(f"CREATE DATABASE {name}"))
    try:
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            env=os.environ | {"DATABASE_URL": url},
            check=True,
        )
        yield url
    finally:
        asyncio.run(_run_on_server(f"DROP DATABASE {name} WITH (FORCE)"))


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture(scope="session")
def instance_urls(database_url: str) -> Iterator[list[str]]:
    ports = [_free_port() for _ in range(INSTANCES)]
    processes = [
        subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port)],
            env=os.environ | {"DATABASE_URL": database_url},
        )
        for port in ports
    ]
    try:
        for port, process in zip(ports, processes, strict=True):
            _wait_until_listening(port, process)
        yield [f"http://127.0.0.1:{port}" for port in ports]
    finally:
        for process in processes:
            process.terminate()
        for process in processes:
            process.wait()


def _wait_until_listening(port: int, process: subprocess.Popen[bytes]) -> None:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline and process.poll() is None:
        with socket.socket() as sock:
            if sock.connect_ex(("127.0.0.1", port)) == 0:
                return
        time.sleep(0.05)
    raise RuntimeError("the service did not start")


class Bank:
    """Reads and prepares stored money. The service has no read endpoint."""

    def __init__(self, conn: asyncpg.Connection) -> None:
        self.conn = conn
        self._money_from_outside = 0

    async def open_firm(self, balance_cents: int = 0, uuid: str | None = None) -> str:
        uuid = uuid or str(uuid4())
        await self.conn.execute(
            "INSERT INTO firms (name, balance_cents, uuid) VALUES ('Test firm', $1, $2)",
            balance_cents,
            uuid,
        )
        self._money_from_outside += balance_cents
        return uuid

    async def top_up(self, uuid: str, cents: int) -> None:
        await self.conn.execute(
            "UPDATE firms SET balance_cents = balance_cents + $1 WHERE uuid = $2", cents, uuid
        )
        self._money_from_outside += cents

    async def balance(self, uuid: str) -> int:
        return await self.conn.fetchval("SELECT balance_cents FROM firms WHERE uuid = $1", uuid)

    async def payments_to(self, uuid: str) -> list[tuple[int, str]]:
        rows = await self.conn.fetch(
            """
            SELECT p.amount_cents, p.description
            FROM payments p JOIN firms f ON f.id = p.payee_firm_id
            WHERE f.uuid = $1 ORDER BY p.id
            """,
            uuid,
        )
        return [tuple(row) for row in rows]

    async def batches(self, payer: str) -> list[tuple[str, str | None]]:
        rows = await self.conn.fetch(
            """
            SELECT b.status, b.denial_code
            FROM bulk_payments b JOIN firms f ON f.id = b.payer_firm_id
            WHERE f.uuid = $1 ORDER BY b.created_at
            """,
            payer,
        )
        return [tuple(row) for row in rows]

    async def check_invariants(self) -> None:
        firms = await self.conn.fetch("SELECT uuid, balance_cents FROM firms")
        assert all(firm["balance_cents"] >= 0 for firm in firms), "a balance is negative"
        total = sum(firm["balance_cents"] for firm in firms)
        assert total == self._money_from_outside, "bulk payments created or lost money"
        assert not await self.conn.fetch(
            """
            SELECT payer_firm_id, idempotency_key FROM bulk_payments
            WHERE status = 'completed' AND idempotency_key IS NOT NULL
            GROUP BY 1, 2 HAVING count(*) > 1
            """
        ), "one key has two completed batches"
        assert not await self.conn.fetch(
            """
            SELECT b.id FROM bulk_payments b LEFT JOIN payments p ON p.bulk_payment_id = b.id
            GROUP BY b.id
            HAVING coalesce(sum(p.amount_cents), 0) <> coalesce(b.total_cents, 0)
                OR count(p.id) <> CASE b.status WHEN 'completed' THEN b.payment_count ELSE 0 END
            """
        ), "the payment rows do not match the batch"


@pytest.fixture
async def bank(database_url: str) -> AsyncIterator[Bank]:
    conn = await asyncpg.connect(dsn(database_url))
    try:
        await conn.execute("TRUNCATE payments, bulk_payments, firms RESTART IDENTITY")
        bank = Bank(conn)
        yield bank
        await bank.check_invariants()
    finally:
        await conn.close()


class Service:
    """Sends each request to the next instance, like a load balancer."""

    def __init__(self, clients: list[httpx.AsyncClient]) -> None:
        self._clients = itertools.cycle(clients)

    async def post(self, body: object, key: str | bytes | None = None) -> httpx.Response:
        """Send `body` as it is when it is raw text or bytes, or else as JSON."""
        headers: dict[str, str | bytes] = {"Content-Type": "application/json"}
        if key is not None:
            headers["Idempotency-Key"] = key
        client = next(self._clients)
        if isinstance(body, str | bytes):
            return await client.post("/bulk-payments", content=body, headers=headers)
        return await client.post("/bulk-payments", json=body, headers=headers)

    async def pay(
        self, payer: str, *payments: tuple[str, str], key: str | None = None
    ) -> httpx.Response:
        return await self.post(bulk_payment(payer, *payments), key)


def bulk_payment(payer: str, *payments: tuple[str, str]) -> dict[str, object]:
    return {
        "payer_firm_uuid": payer,
        "payments": [
            {"payee_firm_uuid": payee, "amount": amount, "description": "Referral fee"}
            for payee, amount in payments
        ],
    }


@pytest.fixture
async def service(instance_urls: list[str]) -> AsyncIterator[Service]:
    limits = httpx.Limits(max_connections=None)
    clients = [httpx.AsyncClient(base_url=url, timeout=60, limits=limits) for url in instance_urls]
    yield Service(clients)
    for client in clients:
        await client.aclose()
