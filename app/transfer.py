"""Decide and execute one bulk payment inside the transaction of the caller."""

import json
from collections import Counter
from dataclasses import dataclass
from enum import StrEnum
from hashlib import sha256
from uuid import UUID, uuid4

from sqlalchemy import ARRAY, BigInteger, Integer, Text, cast, func, insert, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection

from app.models import BulkPayment, Firm, Payment
from app.schemas import BulkPaymentIn

LOCK_TIMEOUT = "5s"


class Denial(StrEnum):
    UNKNOWN_PAYER = "unknown_payer"
    IDEMPOTENCY_KEY_REUSED = "idempotency_key_reused"
    SELF_PAYMENT = "self_payment"
    UNKNOWN_PAYEE = "unknown_payee"
    INSUFFICIENT_FUNDS = "insufficient_funds"


@dataclass(frozen=True)
class Completed:
    batch_id: UUID
    payment_count: int
    total_cents: int
    replayed: bool = False


@dataclass(frozen=True)
class Denied:
    code: Denial
    replayed: bool = False


def fingerprint(request: BulkPaymentIn) -> str:
    """Equal for equal parsed values, so the JSON formatting of a retry does not matter."""
    values = [
        str(request.payer_firm_uuid),
        [[p.amount_cents, str(p.payee_firm_uuid), p.description] for p in request.payments],
    ]
    return sha256(json.dumps(values).encode()).hexdigest()


async def stored_answer(
    conn: AsyncConnection, payer_id: int, key: str | None, request_fingerprint: str
) -> Completed | Denied:
    stored = (
        await conn.execute(
            select(BulkPayment.__table__).where(
                BulkPayment.payer_firm_id == payer_id, BulkPayment.idempotency_key == key
            )
        )
    ).one()
    if stored.fingerprint != request_fingerprint:
        return Denied(Denial.IDEMPOTENCY_KEY_REUSED)
    if stored.status == "denied":
        return Denied(Denial(stored.denial_code), replayed=True)
    return Completed(stored.id, stored.payment_count, stored.total_cents, replayed=True)


async def transfer(
    conn: AsyncConnection, request: BulkPaymentIn, key: str | None
) -> Completed | Denied:
    payer_uuid = str(request.payer_firm_uuid)
    credits: Counter[str] = Counter()
    for payment in request.payments:
        credits[str(payment.payee_firm_uuid)] += payment.amount_cents
    total_cents = credits.total()

    await conn.execute(text(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'"))
    payer_id = await conn.scalar(select(Firm.id).where(Firm.uuid == payer_uuid))
    if payer_id is None:
        return Denied(Denial.UNKNOWN_PAYER)

    # The insert claims the key. A parallel copy waits here until this transaction ends. Without
    # a key there is no conflict, because NULL keys are never equal.
    # The result is not known yet. Nobody sees this row before the commit, and each path below
    # writes the final result.
    batch_id = uuid4()
    request_fingerprint = fingerprint(request)
    claimed = await conn.scalar(
        pg_insert(BulkPayment)
        .values(
            id=batch_id,
            payer_firm_id=payer_id,
            idempotency_key=key,
            fingerprint=request_fingerprint,
            status="completed",
            payment_count=len(request.payments),
        )
        .on_conflict_do_nothing(index_elements=["payer_firm_id", "idempotency_key"])
        .returning(BulkPayment.id)
    )
    if claimed is None:
        return await stored_answer(conn, payer_id, key, request_fingerprint)
    write_result = update(BulkPayment).where(BulkPayment.id == batch_id)

    # FOR NO KEY UPDATE, because FOR UPDATE deadlocks with the foreign key lock of the insert
    # above. See docs/adr/0004.
    firms = {
        firm.uuid: firm
        for firm in await conn.execute(
            select(Firm.id, Firm.uuid, Firm.balance_cents)
            .where(Firm.uuid == func.any(cast([payer_uuid, *credits], ARRAY(Text))))
            .order_by(Firm.id)
            .with_for_update(key_share=True)
        )
    }

    denial = None
    if payer_uuid in credits:
        denial = Denial.SELF_PAYMENT
    elif not credits.keys() <= firms.keys():
        denial = Denial.UNKNOWN_PAYEE
    elif firms[payer_uuid].balance_cents < total_cents:
        denial = Denial.INSUFFICIENT_FUNDS
    if denial:
        await conn.execute(write_result.values(status="denied", denial_code=denial))
        return Denied(denial)

    await conn.execute(
        update(Firm)
        .where(Firm.id == payer_id)
        .values(balance_cents=Firm.balance_cents - total_cents)
    )
    credit = (
        func.unnest(
            cast([firms[uuid].id for uuid in credits], ARRAY(Integer)),
            cast(list(credits.values()), ARRAY(BigInteger)),
        )
        .table_valued("firm_id", "cents")
        .render_derived()
    )
    await conn.execute(
        update(Firm)
        .where(Firm.id == credit.c.firm_id)
        .values(balance_cents=Firm.balance_cents + credit.c.cents)
    )
    # A list makes the driver run one small statement per row in batches, so the limit of
    # parameters per statement does not apply.
    await conn.execute(
        insert(Payment),
        [
            {
                "bulk_payment_id": batch_id,
                "payer_firm_id": payer_id,
                "payee_firm_id": firms[str(payment.payee_firm_uuid)].id,
                "amount_cents": payment.amount_cents,
                "description": payment.description,
            }
            for payment in request.payments
        ],
    )
    await conn.execute(write_result.values(total_cents=total_cents))
    return Completed(batch_id, len(request.payments), total_cents)
