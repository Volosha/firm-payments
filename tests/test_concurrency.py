"""Parallel requests on two instances, and failures in the middle of a request."""

import asyncio
from collections import Counter
from collections.abc import AsyncIterator

import asyncpg
import pytest
from conftest import Bank, Service, dsn


async def test_parallel_requests_cannot_overspend(bank: Bank, service: Service) -> None:
    payer = await bank.open_firm(7500)
    payee = await bank.open_firm()

    responses = await asyncio.gather(
        *(service.pay(payer, (payee, "10"), key=str(n)) for n in range(20))
    )

    assert Counter(response.status_code for response in responses) == {201: 7, 422: 13}
    assert await bank.balance(payer) == 500
    assert await bank.balance(payee) == 7000


async def test_firms_can_pay_each_other_at_the_same_time(bank: Bank, service: Service) -> None:
    firms = [await bank.open_firm(100_000) for _ in range(3)]

    responses = await asyncio.gather(
        *(
            service.pay(payer, *[(payee, "1") for payee in reversed(firms) if payee != payer])
            for _ in range(20)
            for payer in firms
        )
    )

    assert Counter(response.status_code for response in responses) == {201: 60}
    assert [await bank.balance(firm) for firm in firms] == [100_000] * 3


async def test_parallel_credits_from_many_payers_all_count(bank: Bank, service: Service) -> None:
    payee = await bank.open_firm()
    payers = [await bank.open_firm(100) for _ in range(30)]

    responses = await asyncio.gather(*(service.pay(payer, (payee, "1")) for payer in payers))

    assert {response.status_code for response in responses} == {201}
    assert await bank.balance(payee) == 3000


async def test_batch_above_the_database_parameter_limit(bank: Bank, service: Service) -> None:
    payer = await bank.open_firm(70_000)
    payees = [await bank.open_firm() for _ in range(2)]

    response = await service.pay(payer, *[(payees[n % 2], "0.01") for n in range(70_000)])

    assert response.status_code == 201
    assert response.json()["payment_count"] == 70_000
    assert [await bank.balance(payee) for payee in payees] == [35_000, 35_000]


async def test_database_error_in_the_middle_changes_nothing(bank: Bank, service: Service) -> None:
    payer = await bank.open_firm(1000)
    payee = await bank.open_firm()
    await bank.conn.execute(
        """
        CREATE FUNCTION fail() RETURNS trigger LANGUAGE plpgsql
            AS $$ BEGIN RAISE 'forced error'; END $$;
        CREATE TRIGGER fail AFTER INSERT ON payments EXECUTE FUNCTION fail();
        """
    )
    try:
        failed = await service.pay(payer, (payee, "1"), key="k")
    finally:
        await bank.conn.execute("DROP FUNCTION fail CASCADE")

    assert failed.status_code == 500
    assert failed.json()["code"] == "internal_error"
    assert await bank.balance(payer) == 1000
    assert await bank.batches(payer) == []

    assert (await service.pay(payer, (payee, "1"), key="k")).status_code == 201


@pytest.fixture
async def other_session(database_url: str, bank: Bank) -> AsyncIterator[asyncpg.Connection]:
    """Another program that locks firm rows. Its locks end before the invariant check."""
    conn = await asyncpg.connect(dsn(database_url))
    yield conn
    await conn.close()


# Only this test database: other programs can use the same server.
FROM_BLOCKED_SESSIONS = (
    "FROM pg_stat_activity WHERE datname = current_database() AND wait_event_type = 'Lock'"
)


async def lock(session: asyncpg.Connection, firm: str) -> None:
    await session.execute("SELECT 1 FROM firms WHERE uuid = $1 FOR NO KEY UPDATE", firm)


async def wait_until_blocked(bank: Bank) -> None:
    async with asyncio.timeout(4):
        while not await bank.conn.fetchval(f"SELECT count(*) {FROM_BLOCKED_SESSIONS}"):
            await asyncio.sleep(0.02)


async def test_long_lock_wait_returns_503_and_a_retry_completes(
    bank: Bank, service: Service, other_session: asyncpg.Connection
) -> None:
    payer = await bank.open_firm(1000)
    payee = await bank.open_firm()

    async with other_session.transaction():
        await lock(other_session, payee)
        async with asyncio.timeout(10):
            blocked = await service.pay(payer, (payee, "1"), key="k")

    assert blocked.status_code == 503
    assert blocked.json()["code"] == "temporarily_unavailable"
    assert await bank.batches(payer) == []

    assert (await service.pay(payer, (payee, "1"), key="k")).status_code == 201


async def test_requests_do_not_queue_for_a_free_database_connection(
    bank: Bank, service: Service, other_session: asyncpg.Connection
) -> None:
    """One stuck transaction must not make the full service hang."""
    payee = await bank.open_firm()
    # Many more requests than database connections. Each request has its own payer, so it waits
    # for one lock only: 5 seconds for a connection and then 5 seconds for the lock.
    payers = [await bank.open_firm(100) for _ in range(120)]

    async with other_session.transaction():
        for payer in payers:
            await lock(other_session, payer)
        async with asyncio.timeout(14):
            responses = await asyncio.gather(
                *(service.pay(payer, (payee, "1")) for payer in payers)
            )

    assert Counter(response.status_code for response in responses) == {503: 120}
    assert {response.json()["code"] for response in responses} == {"temporarily_unavailable"}


async def test_deadlock_with_another_program_returns_503_and_a_retry_completes(
    bank: Bank, service: Service, other_session: asyncpg.Connection
) -> None:
    payer = await bank.open_firm(1000)
    payee = await bank.open_firm()
    # The service then detects the deadlock first, so PostgreSQL stops the service transaction.
    await other_session.execute("SET deadlock_timeout = '10s'")

    async with other_session.transaction():
        await lock(other_session, payee)
        request = asyncio.create_task(service.pay(payer, (payee, "1"), key="k"))
        await wait_until_blocked(bank)
        await lock(other_session, payer)
        blocked = await request

    assert blocked.status_code == 503
    assert (await service.pay(payer, (payee, "1"), key="k")).status_code == 201


async def test_lost_database_connection_changes_nothing(
    bank: Bank, service: Service, other_session: asyncpg.Connection
) -> None:
    """The same rollback protects against an instance crash before the commit."""
    payer = await bank.open_firm(1000)
    payee = await bank.open_firm()

    async with other_session.transaction():
        await lock(other_session, payee)
        request = asyncio.create_task(service.pay(payer, (payee, "1"), key="k"))
        await wait_until_blocked(bank)
        await bank.conn.execute(f"SELECT pg_terminate_backend(pid) {FROM_BLOCKED_SESSIONS}")
        failed = await request

    assert failed.status_code == 500
    assert await bank.batches(payer) == []
    assert (await service.pay(payer, (payee, "1"), key="k")).status_code == 201
