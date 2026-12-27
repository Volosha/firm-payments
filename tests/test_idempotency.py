"""One key has one final answer, and its money moves at most once."""

import asyncio
import json
from copy import deepcopy

import pytest
from conftest import UNKNOWN, Bank, Service, bulk_payment

REPLAYED = "Idempotent-Replayed"


async def test_retry_after_success_pays_once(bank: Bank, service: Service) -> None:
    payer = await bank.open_firm(1000)
    payee = await bank.open_firm()

    first = await service.pay(payer, (payee, "4.50"), key="k")
    retry = await service.pay(payer, (payee, "4.50"), key="k")

    assert (first.status_code, retry.status_code) == (201, 201)
    assert retry.json() == first.json()
    assert REPLAYED not in first.headers
    assert retry.headers[REPLAYED] == "true"
    assert await bank.balance(payer) == 550


async def test_requests_without_a_key_are_separate_payments(bank: Bank, service: Service) -> None:
    payer = await bank.open_firm(1000)
    payee = await bank.open_firm()

    first = await service.pay(payer, (payee, "1"))
    second = await service.pay(payer, (payee, "1"))

    assert (first.status_code, second.status_code) == (201, 201)
    assert first.json()["id"] != second.json()["id"]
    assert REPLAYED not in second.headers
    assert await bank.balance(payee) == 200


async def test_parallel_copies_pay_once(bank: Bank, service: Service) -> None:
    payer = await bank.open_firm(100_000)
    payee = await bank.open_firm()

    responses = await asyncio.gather(
        *(service.pay(payer, (payee, "10"), key="k") for _ in range(20))
    )

    assert {response.status_code for response in responses} == {201}
    assert len({response.text for response in responses}) == 1
    assert sum(REPLAYED in response.headers for response in responses) == 19
    assert await bank.balance(payee) == 1000


async def test_denial_for_low_funds_is_final_for_the_key(bank: Bank, service: Service) -> None:
    payer = await bank.open_firm(100)
    payee = await bank.open_firm()

    denied = await service.pay(payer, (payee, "5"), key="k")
    await bank.top_up(payer, 1000)
    late_copy = await service.pay(payer, (payee, "5"), key="k")

    assert (denied.status_code, late_copy.status_code) == (422, 422)
    assert late_copy.json() == denied.json()
    assert late_copy.headers[REPLAYED] == "true"
    assert await bank.balance(payee) == 0

    assert (await service.pay(payer, (payee, "5"), key="new")).status_code == 201


async def test_denial_for_unknown_payee_is_final_for_the_key(bank: Bank, service: Service) -> None:
    payer = await bank.open_firm(1000)

    denied = await service.pay(payer, (UNKNOWN, "5"), key="k")
    await bank.open_firm(0, UNKNOWN)
    late_copy = await service.pay(payer, (UNKNOWN, "5"), key="k")

    assert late_copy.status_code == 422
    assert late_copy.json() == denied.json()
    assert await bank.balance(UNKNOWN) == 0


async def test_denial_for_self_payment_is_replayed(bank: Bank, service: Service) -> None:
    payer = await bank.open_firm(1000)

    denied = await service.pay(payer, (payer, "5"), key="k")
    retry = await service.pay(payer, (payer, "5"), key="k")

    assert retry.status_code == 422
    assert retry.json() == denied.json()
    assert retry.headers[REPLAYED] == "true"


async def test_unknown_payer_does_not_use_the_key(bank: Bank, service: Service) -> None:
    payee = await bank.open_firm()

    denied = await service.pay(UNKNOWN, (payee, "5"), key="k")
    await bank.open_firm(1000, UNKNOWN)
    retry = await service.pay(UNKNOWN, (payee, "5"), key="k")

    assert (denied.status_code, retry.status_code) == (422, 201)
    assert denied.json()["code"] == "unknown_payer"


async def test_two_payers_can_use_the_same_key(bank: Bank, service: Service) -> None:
    first_payer = await bank.open_firm(100)
    second_payer = await bank.open_firm(100)
    payee = await bank.open_firm()

    first = await service.pay(first_payer, (payee, "1"), key="august-2026")
    second = await service.pay(second_payer, (payee, "1"), key="august-2026")

    assert (first.status_code, second.status_code) == (201, 201)
    assert await bank.balance(payee) == 200


@pytest.fixture
async def paid(bank: Bank, service: Service) -> dict[str, object]:
    """A completed request with the key `k`."""
    payer = await bank.open_firm(100_000)
    payees = [await bank.open_firm(), await bank.open_firm()]
    body = bulk_payment(payer, (payees[0], "300"), (payees[1], "5.5"))
    assert (await service.post(body, "k")).status_code == 201
    return body


def change_amount(body: dict) -> None:
    body["payments"][0]["amount"] = "300.01"


def change_description(body: dict) -> None:
    body["payments"][0]["description"] = "Other debt"


def change_payee(body: dict) -> None:
    body["payments"][0]["payee_firm_uuid"] = body["payments"][1]["payee_firm_uuid"]


def change_order(body: dict) -> None:
    body["payments"].reverse()


def remove_payment(body: dict) -> None:
    body["payments"].pop()


def make_it_deniable(body: dict) -> None:
    body["payments"][0]["payee_firm_uuid"] = body["payer_firm_uuid"]


@pytest.mark.parametrize(
    "change",
    [
        change_amount,
        change_description,
        change_payee,
        change_order,
        remove_payment,
        make_it_deniable,
    ],
)
async def test_key_with_a_different_request_is_an_error(
    service: Service, paid: dict, change
) -> None:
    original = deepcopy(paid)
    change(paid)

    reused = await service.post(paid, "k")

    assert reused.status_code == 422
    assert reused.json()["code"] == "idempotency_key_reused"
    assert REPLAYED not in reused.headers
    assert (await service.post(original, "k")).status_code == 201


async def test_other_formatting_of_the_same_request_is_a_retry(
    service: Service, paid: dict
) -> None:
    paid["payer_firm_uuid"] = paid["payer_firm_uuid"].upper()
    paid["payments"][0]["amount"] = "300.00"
    paid["payments"][1]["amount"] = "5.50"
    paid["note"] = "an unknown field"
    text = json.dumps(paid, indent=4, sort_keys=True)

    retry = await service.post(text, "k")

    assert retry.status_code == 201
    assert retry.headers[REPLAYED] == "true"
