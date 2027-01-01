"""кошелёк лояльности: счета, начисления бонусов и журнал

Revision ID: 072_loyalty_wallet
Revises: 071_store_dashboard
Create Date: 2027-01-01
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "072_loyalty_wallet"
down_revision: Union[str, None] = "071_store_dashboard"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "loyalty_accounts",
        sa.Column("id", sa.String(length=26), primary_key=True),
        sa.Column("phone", sa.String(length=16), nullable=False),
        sa.Column("name", sa.String(length=256), nullable=True),
        sa.Column("last_name", sa.String(length=256), nullable=True),
        sa.Column("discount_percent", sa.SmallInteger(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "discount_percent IS NULL OR discount_percent IN (5, 10, 15)",
            name="ck_loyalty_accounts_discount",
        ),
        sa.UniqueConstraint("phone", name="uq_loyalty_accounts_phone"),
    )
    op.create_table(
        "bonus_grants",
        sa.Column("id", sa.String(length=26), primary_key=True),
        sa.Column("account_id", sa.String(length=26), nullable=False),
        sa.Column("amount", sa.Integer(), nullable=False),
        sa.Column("remaining", sa.Integer(), nullable=False),
        sa.Column("issued_on", sa.Date(), nullable=False),
        sa.Column("expires_on", sa.Date(), nullable=False),
        sa.Column("campaign", sa.String(length=128), nullable=True),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("employee", sa.String(length=128), nullable=True),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("amount > 0", name="ck_bonus_grants_amount"),
        sa.CheckConstraint(
            "remaining >= 0 AND remaining <= amount",
            name="ck_bonus_grants_remaining",
        ),
        sa.CheckConstraint("source IN ('giftcard', 'mcp')", name="ck_bonus_grants_source"),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["loyalty_accounts.id"],
            ondelete="RESTRICT",
        ),
    )
    op.create_index("ix_bonus_grants_account_id", "bonus_grants", ["account_id"])
    op.create_index(
        "uq_bonus_grants_account_campaign_active",
        "bonus_grants",
        ["account_id", "campaign"],
        unique=True,
        postgresql_where=sa.text("campaign IS NOT NULL AND cancelled_at IS NULL"),
    )
    op.create_table(
        "bonus_operations",
        sa.Column("id", sa.String(length=26), primary_key=True),
        sa.Column("grant_id", sa.String(length=26), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("delta", sa.Integer(), nullable=False),
        sa.Column("sale_ref", sa.String(length=64), nullable=True),
        sa.Column("employee", sa.String(length=128), nullable=True),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "kind IN ('GRANT', 'SPEND', 'RETURN', 'CANCEL')",
            name="ck_bonus_operations_kind",
        ),
        sa.ForeignKeyConstraint(
            ["grant_id"],
            ["bonus_grants.id"],
            ondelete="RESTRICT",
        ),
    )
    op.create_index("ix_bonus_operations_grant_id", "bonus_operations", ["grant_id"])
    op.create_index(
        "uq_bonus_operations_grant_kind_sale",
        "bonus_operations",
        ["grant_id", "kind", "sale_ref"],
        unique=True,
        postgresql_where=sa.text("sale_ref IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_bonus_operations_grant_kind_sale", table_name="bonus_operations")
    op.drop_index("ix_bonus_operations_grant_id", table_name="bonus_operations")
    op.drop_table("bonus_operations")
    op.drop_index("uq_bonus_grants_account_campaign_active", table_name="bonus_grants")
    op.drop_index("ix_bonus_grants_account_id", table_name="bonus_grants")
    op.drop_table("bonus_grants")
    op.drop_table("loyalty_accounts")
