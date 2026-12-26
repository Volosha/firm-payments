"""Bad format returns 400, moves no money, and does not use the idempotency key."""

import json

import pytest
from conftest import Bank, Service, bulk_payment

UUID = "8b2e4c71-0d3a-4f6e-b1c9-5a7d2e9f4c10"


@pytest.fixture
async def payer(bank: Bank) -> str:
    return await bank.open_firm(100_000)


@pytest.fixture
async def payee(bank: Bank) -> str:
    return await bank.open_firm()


BAD_AMOUNTS = [
    "0", "0.00", "", "1.234", "1e3", "+1", "-5", " 5 ", "5\n", ".5", "5.", "NaN", "Infinity",
    "1,000", "1_000", "0x1", "٣", "１", "1" * 16, 5, 5.5, True, None,
]  # fmt: skip


@pytest.mark.parametrize("amount", BAD_AMOUNTS)
async def test_bad_amount(
    bank: Bank, service: Service, payer: str, payee: str, amount: object
) -> None:
    body = bulk_payment(payer, (payee, "1"), (payee, amount))  # type: ignore[arg-type]

    await assert_rejected_and_key_is_free(bank, service, payer, payee, body)


VALID = {"payee_firm_uuid": UUID, "amount": "1", "description": ""}

BAD_BODIES: dict[str, object] = {
    "no body": b"",
    "bad JSON": b'{"payer_firm_uuid": ',
    "not UTF-8": b'{"payer_firm_uuid": "\xff"}',
    "deep nesting": b"[" * 100_000,
    "not an object": [],
    "no payer": {"payments": [VALID]},
    "bad payer": {"payer_firm_uuid": "1", "payments": [VALID]},
    "no payments": {"payer_firm_uuid": UUID},
    "empty payments": {"payer_firm_uuid": UUID, "payments": []},
    "no amount": {
        "payer_firm_uuid": UUID,
        "payments": [{"payee_firm_uuid": UUID, "description": ""}],
    },
    "bad payee": {"payer_firm_uuid": UUID, "payments": [VALID | {"payee_firm_uuid": "x"}]},
    "no description": {
        "payer_firm_uuid": UUID,
        "payments": [{"payee_firm_uuid": UUID, "amount": "1"}],
    },
    "null description": {"payer_firm_uuid": UUID, "payments": [VALID | {"description": None}]},
    "NUL in description": {"payer_firm_uuid": UUID, "payments": [VALID | {"description": "a\0b"}]},
    "half of a surrogate pair": {
        "payer_firm_uuid": UUID,
        "payments": [VALID | {"description": "\ud800"}],
    },
}


@pytest.mark.parametrize("name", BAD_BODIES)
async def test_bad_body(bank: Bank, service: Service, payer: str, payee: str, name: str) -> None:
    body = BAD_BODIES[name]
    if not isinstance(body, bytes):
        body = json.dumps(body)

    await assert_rejected_and_key_is_free(bank, service, payer, payee, body)


async def assert_rejected_and_key_is_free(
    bank: Bank, service: Service, payer: str, payee: str, body: object
) -> None:
    rejected = await service.post(body, key="key")
    assert rejected.status_code == 400
    assert rejected.json()["code"] == "invalid_request"
    assert await bank.batches(payer) == []

    accepted = await service.pay(payer, (payee, "1"), key="key")
    assert accepted.status_code == 201


@pytest.mark.parametrize("key", ["", "k" * 256, b"caf\xc3\xa9", b"a\tb"])
async def test_bad_key(
    bank: Bank, service: Service, payer: str, payee: str, key: str | bytes
) -> None:
    response = await service.post(bulk_payment(payer, (payee, "1")), key=key)

    assert response.status_code == 400
    assert response.json()["code"] == "invalid_request"
    assert "idempotency-key" in response.json()["message"].lower()
    assert await bank.batches(payer) == []


@pytest.mark.parametrize("key", ["k", "~" * 255, "a b"])
async def test_good_key(service: Service, payer: str, payee: str, key: str) -> None:
    assert (await service.pay(payer, (payee, "1"), key=key)).status_code == 201


@pytest.mark.parametrize(
    ("amount", "cents"),
    [("300", 30000), ("5.5", 550), ("1.75", 175), ("0.01", 1), ("0.10", 10), ("007", 700)],
)
async def test_good_amount(
    bank: Bank, service: Service, payer: str, payee: str, amount: str, cents: int
) -> None:
    assert (await service.pay(payer, (payee, amount))).status_code == 201
    assert await bank.balance(payee) == cents


async def test_empty_description_and_unknown_fields_are_fine(
    bank: Bank, service: Service, payer: str, payee: str
) -> None:
    payment = {"payee_firm_uuid": payee, "amount": "1", "description": "", "note": "x"}
    body = {"payer_firm_uuid": payer, "payments": [payment], "currency": "USD"}

    assert (await service.post(body)).status_code == 201
    assert await bank.payments_to(payee) == [(100, "")]
