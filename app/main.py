from collections.abc import Mapping
from http import HTTPStatus
from typing import Annotated

from fastapi import FastAPI, Header, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.ext.asyncio import create_async_engine
from starlette.exceptions import HTTPException

from app.config import DATABASE_URL
from app.schemas import BulkPaymentIn, BulkPaymentOut, ErrorOut
from app.transfer import Denial, Denied, transfer

DENIAL_MESSAGES = {
    Denial.UNKNOWN_PAYER: "The payer firm does not exist.",
    Denial.IDEMPOTENCY_KEY_REUSED: "This idempotency key belongs to a different request.",
    Denial.SELF_PAYMENT: "The payer firm is also a payee. A firm cannot pay itself.",
    Denial.UNKNOWN_PAYEE: "At least one payee firm does not exist.",
    Denial.INSUFFICIENT_FUNDS: "The balance of the payer firm is lower than the total.",
}

# SQLSTATE codes: https://www.postgresql.org/docs/16/errcodes-appendix.html
LOCK_NOT_AVAILABLE = "55P03"
DEADLOCK_DETECTED = "40P01"

# How long a request waits for a free database connection.
POOL_TIMEOUT_SECONDS = 5

engine = create_async_engine(
    DATABASE_URL,
    isolation_level="READ COMMITTED",
    pool_size=15,
    # With overflow connections, SQLAlchemy can start a second full wait after a timeout.
    max_overflow=0,
    pool_timeout=POOL_TIMEOUT_SECONDS,
)
app = FastAPI(title="Firm Payments")


def error(
    status: int, code: str, message: str, headers: Mapping[str, str] | None = None
) -> JSONResponse:
    return JSONResponse(ErrorOut(code=code, message=message).model_dump(), status, headers)


@app.exception_handler(RequestValidationError)
async def on_bad_field(_: Request, exc: RequestValidationError) -> JSONResponse:
    first = exc.errors()[0]
    place = ".".join(str(part) for part in first["loc"])
    return error(400, "invalid_request", f"{place}: {first['msg']}")


@app.exception_handler(HTTPException)
async def on_http_error(_: Request, exc: HTTPException) -> JSONResponse:
    # FastAPI raises 400 here for a body that it cannot decode.
    code = "invalid_request" if exc.status_code == 400 else HTTPStatus(exc.status_code).name.lower()
    return error(exc.status_code, code, exc.detail, exc.headers)


@app.exception_handler(DBAPIError)
async def on_database_error(_: Request, exc: DBAPIError) -> JSONResponse:
    if getattr(exc.orig, "sqlstate", None) not in (LOCK_NOT_AVAILABLE, DEADLOCK_DETECTED):
        raise exc
    return temporarily_unavailable()


@app.exception_handler(PoolTimeoutError)
async def on_full_pool(_: Request, exc: PoolTimeoutError) -> JSONResponse:
    return temporarily_unavailable()


def temporarily_unavailable() -> JSONResponse:
    return error(
        503,
        "temporarily_unavailable",
        "The service is busy. No money moved. "
        "Send the same request again, with the same key if it had one.",
    )


@app.exception_handler(Exception)
async def on_unexpected_error(_: Request, exc: Exception) -> JSONResponse:
    return error(500, "internal_error", "The service failed to process the request.")


@app.post(
    "/bulk-payments",
    status_code=201,
    response_model=BulkPaymentOut,
    responses={400: {"model": ErrorOut}, 422: {"model": ErrorOut}, 503: {"model": ErrorOut}},
)
async def create_bulk_payment(
    request: BulkPaymentIn,
    response: Response,
    idempotency_key: Annotated[
        str | None, Header(min_length=1, max_length=255, pattern=r"^[\x20-\x7e]+$")
    ] = None,
) -> BulkPaymentOut | JSONResponse:
    async with engine.begin() as conn:
        result = await transfer(conn, request, idempotency_key)
    # The transaction is committed here, so the answer is final before the client sees it.
    headers = {"Idempotent-Replayed": "true"} if result.replayed else {}
    if isinstance(result, Denied):
        return error(422, result.code, DENIAL_MESSAGES[result.code], headers)
    response.headers.update(headers)
    return BulkPaymentOut(
        id=result.batch_id,
        status="completed",
        payment_count=result.payment_count,
        total=f"{result.total_cents // 100}.{result.total_cents % 100:02d}",
    )
