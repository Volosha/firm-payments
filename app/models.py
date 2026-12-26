from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    MetaData,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    metadata = MetaData(
        naming_convention={
            "pk": "pk_%(table_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s",
            "uq": "uq_%(table_name)s_%(column_0_N_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "ix": "ix_%(table_name)s_%(column_0_name)s",
        }
    )


class Firm(Base):
    __tablename__ = "firms"
    __table_args__ = (CheckConstraint("balance_cents >= 0", name="balance_not_negative"),)

    id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    balance_cents: Mapped[int] = mapped_column(BigInteger)
    uuid: Mapped[str] = mapped_column(Text, unique=True)


class BulkPayment(Base):
    """One accepted request. `idempotency_key` is NULL when the client sent no key."""

    __tablename__ = "bulk_payments"
    __table_args__ = (
        UniqueConstraint("payer_firm_id", "idempotency_key"),
        CheckConstraint("status IN ('completed', 'denied')", name="status_known"),
        CheckConstraint(
            "(status = 'denied') = (denial_code IS NOT NULL)", name="denial_code_only_if_denied"
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    payer_firm_id: Mapped[int] = mapped_column(ForeignKey("firms.id"))
    idempotency_key: Mapped[str | None] = mapped_column(Text)
    fingerprint: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    denial_code: Mapped[str | None] = mapped_column(Text)
    payment_count: Mapped[int]
    total_cents: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Payment(Base):
    __tablename__ = "payments"
    __table_args__ = (CheckConstraint("amount_cents > 0", name="amount_positive"),)

    id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    # The index is for support: find the payments of one batch.
    bulk_payment_id: Mapped[UUID] = mapped_column(ForeignKey("bulk_payments.id"), index=True)
    payer_firm_id: Mapped[int] = mapped_column(ForeignKey("firms.id"))
    payee_firm_id: Mapped[int] = mapped_column(ForeignKey("firms.id"))
    amount_cents: Mapped[int] = mapped_column(BigInteger)
    description: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
