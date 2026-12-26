import re
from typing import Annotated
from uuid import UUID

from pydantic import AfterValidator, BaseModel, Field

# PostgreSQL text cannot hold NUL. Half of a surrogate pair is not valid UTF-8.
UNSTORABLE = re.compile("[\0\ud800-\udfff]")


def _above_zero(amount: str) -> str:
    if not amount.strip("0."):
        raise ValueError("The amount must be above zero")
    return amount


def _storable(text: str) -> str:
    if UNSTORABLE.search(text):
        raise ValueError("The text contains a character that the database cannot store")
    return text


class PaymentIn(BaseModel):
    # [0-9] and not \d, because \d also matches digits of other alphabets.
    amount: Annotated[
        str, Field(pattern=r"^[0-9]{1,15}(\.[0-9]{1,2})?$"), AfterValidator(_above_zero)
    ]
    payee_firm_uuid: UUID
    description: Annotated[str, AfterValidator(_storable)]

    @property
    def amount_cents(self) -> int:
        dollars, _, cents = self.amount.partition(".")
        return int(dollars) * 100 + int(cents.ljust(2, "0"))


class BulkPaymentIn(BaseModel):
    payer_firm_uuid: UUID
    payments: Annotated[list[PaymentIn], Field(min_length=1)]


class BulkPaymentOut(BaseModel):
    id: UUID
    status: str
    payment_count: int
    total: str


class ErrorOut(BaseModel):
    code: str
    message: str
