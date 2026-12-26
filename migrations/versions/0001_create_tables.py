"""create tables"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "firms",
        sa.Column("id", sa.Integer(), sa.Identity(always=False), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("balance_cents", sa.BigInteger(), nullable=False),
        sa.Column("uuid", sa.Text(), nullable=False),
        sa.CheckConstraint("balance_cents >= 0", name=op.f("ck_firms_balance_not_negative")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_firms")),
        sa.UniqueConstraint("uuid", name=op.f("uq_firms_uuid")),
    )
    op.create_table(
        "bulk_payments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("payer_firm_id", sa.Integer(), nullable=False),
        sa.Column("idempotency_key", sa.Text(), nullable=True),
        sa.Column("fingerprint", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("denial_code", sa.Text(), nullable=True),
        sa.Column("payment_count", sa.Integer(), nullable=False),
        sa.Column("total_cents", sa.BigInteger(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(status = 'denied') = (denial_code IS NOT NULL)",
            name=op.f("ck_bulk_payments_denial_code_only_if_denied"),
        ),
        sa.CheckConstraint(
            "status IN ('completed', 'denied')", name=op.f("ck_bulk_payments_status_known")
        ),
        sa.ForeignKeyConstraint(
            ["payer_firm_id"], ["firms.id"], name=op.f("fk_bulk_payments_payer_firm_id")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_bulk_payments")),
        sa.UniqueConstraint(
            "payer_firm_id",
            "idempotency_key",
            name=op.f("uq_bulk_payments_payer_firm_id_idempotency_key"),
        ),
    )
    op.create_table(
        "payments",
        sa.Column("id", sa.Integer(), sa.Identity(always=False), nullable=False),
        sa.Column("bulk_payment_id", sa.Uuid(), nullable=False),
        sa.Column("payer_firm_id", sa.Integer(), nullable=False),
        sa.Column("payee_firm_id", sa.Integer(), nullable=False),
        sa.Column("amount_cents", sa.BigInteger(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("amount_cents > 0", name=op.f("ck_payments_amount_positive")),
        sa.ForeignKeyConstraint(
            ["bulk_payment_id"], ["bulk_payments.id"], name=op.f("fk_payments_bulk_payment_id")
        ),
        sa.ForeignKeyConstraint(
            ["payee_firm_id"], ["firms.id"], name=op.f("fk_payments_payee_firm_id")
        ),
        sa.ForeignKeyConstraint(
            ["payer_firm_id"], ["firms.id"], name=op.f("fk_payments_payer_firm_id")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_payments")),
    )
    op.create_index(
        op.f("ix_payments_bulk_payment_id"), "payments", ["bulk_payment_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_payments_bulk_payment_id"), table_name="payments")
    op.drop_table("payments")
    op.drop_table("bulk_payments")
    op.drop_table("firms")
