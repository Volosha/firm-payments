"""Load the three sample firms from the challenge. A second run changes nothing."""

import asyncio

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import create_async_engine

from app.config import DATABASE_URL
from app.models import Firm

SAMPLE_FIRMS = [
    ("Pinecrest CPA Group", 5000000, "3f1c9a2e-7b4d-4c1e-9a55-2d8e6f0b7c41"),
    ("Lopez Bookkeeping", 50000, "8b2e4c71-0d3a-4f6e-b1c9-5a7d2e9f4c10"),
    ("Nair Tax Services", 200000, "e5f18b3c-2a9d-4c07-8e6b-1d4a7f9c3b25"),
]


async def main() -> None:
    engine = create_async_engine(DATABASE_URL)
    async with engine.begin() as conn:
        await conn.execute(
            insert(Firm).on_conflict_do_nothing(index_elements=["uuid"]),
            [
                {"name": name, "balance_cents": balance_cents, "uuid": uuid}
                for name, balance_cents, uuid in SAMPLE_FIRMS
            ],
        )
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
