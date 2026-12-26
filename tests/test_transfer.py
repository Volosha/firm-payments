"""The money moves completely or not at all."""

from uuid import UUID

import pytest
from conftest import UNKNOWN, Bank, Service

PINECREST = "3f1c9a2e-7b4d-4c1e-9a55-2d8e6f0b7c41"
LOPEZ = "8b2e4c71-0d3a-4f6e-b1c9-5a7d2e9f4c10"
NAIR = "e5f18b3c-2a9d-4c07-8e6b-1d4a7f9c3b25"

CHALLENGE_SAMPLE = {
    "payer_firm_uuid": PINECREST,
    "payments": [
        {
            "amount": "6250",
            "payee_firm_uuid": NAIR,
            "description": "Overflow returns, August 2026",
        },
        {
            "amount": "5800.5",
            "payee_firm_uuid": NAIR,
            "description": "Amended returns, August 2026",
        },
        {
            "amount": "1200.75",
            "payee_firm_uuid": LOPEZ,
            "description": "Bookkeeping cleanup, 3 clients",
        },
    ],
}


async def test_challenge_sample_works_without_a_key(bank: Bank, service: Service) -> None:
    await bank.open_firm(5000000, PINECREST)
    await bank.open_firm(50000, LOPEZ)
    await bank.open_firm(200000, NAIR)

    response = await service.post(CHALLENGE_SAMPLE)

    assert response.status_code == 201
    body = response.json()
    UUID(body.pop("id"))
    assert body == {"status": "completed", "payment_count": 3, "total": "13251.25"}
    assert await bank.balance(PINECREST) == 3674875
    assert await bank.balance(LOPEZ) == 170075
    assert await bank.balance(NAIR) == 1405050
    assert await bank.payments_to(NAIR) == [
        (625000, "Overflow returns, August 2026"),
        (580050, "Amended returns, August 2026"),
    ]


async def test_payer_can_spend_the_balance_to_exactly_zero(bank: Bank, service: Service) -> None:
    payer = await bank.open_firm(10050)
    payee = await bank.open_firm()

    response = await service.pay(payer, (payee, "100"), (payee, "0.50"))

    assert response.status_code == 201
    assert await bank.balance(payer) == 0
    assert await bank.balance(payee) == 10050


async def test_one_missing_cent_denies_the_entire_request(bank: Bank, service: Service) -> None:
    payer = await bank.open_firm(10050)
    payee = await bank.open_firm()

    response = await service.pay(payer, (payee, "100"), (payee, "0.51"))

    assert response.status_code == 422
    assert response.json()["code"] == "insufficient_funds"
    assert await bank.balance(payer) == 10050
    assert await bank.balance(payee) == 0
    assert await bank.batches(payer) == [("denied", "insufficient_funds")]


async def test_total_above_the_bigint_range_is_a_denial(bank: Bank, service: Service) -> None:
    payer = await bank.open_firm(100)
    payee = await bank.open_firm()

    response = await service.pay(payer, *[(payee, "999999999999999.99")] * 100)

    assert response.status_code == 422
    assert response.json()["code"] == "insufficient_funds"


async def test_balance_can_grow_above_the_integer_range(bank: Bank, service: Service) -> None:
    payer = await bank.open_firm(3_000_000_000)
    payee = await bank.open_firm(2_147_483_647)

    response = await service.pay(payer, (payee, "30000000"))

    assert response.status_code == 201
    assert await bank.balance(payee) == 5_147_483_647


async def test_unknown_payer_is_denied(bank: Bank, service: Service) -> None:
    payee = await bank.open_firm()

    response = await service.pay(UNKNOWN, (payee, "1"))

    assert response.status_code == 422
    assert response.json()["code"] == "unknown_payer"


@pytest.mark.parametrize(
    ("payees", "code"),
    [
        (["payee", "unknown"], "unknown_payee"),
        (["payee", "payer"], "self_payment"),
        (["unknown", "payer"], "self_payment"),
    ],
)
async def test_one_bad_payee_denies_the_entire_request(
    bank: Bank, service: Service, payees: list[str], code: str
) -> None:
    payer = await bank.open_firm(100)
    payee = await bank.open_firm()
    uuids = {"payer": payer, "payee": payee, "unknown": UNKNOWN}

    # The total is also too high, so this checks that the more specific denial wins.
    response = await service.pay(payer, *[(uuids[name], "1000") for name in payees])

    assert response.status_code == 422
    assert response.json()["code"] == code
    assert await bank.balance(payer) == 100
    assert await bank.batches(payer) == [("denied", code)]


async def test_firm_uuid_matches_in_any_letter_case(bank: Bank, service: Service) -> None:
    payer = await bank.open_firm(100)
    payee = await bank.open_firm()

    response = await service.pay(payer.upper(), (payee.upper(), "1"))

    assert response.status_code == 201
