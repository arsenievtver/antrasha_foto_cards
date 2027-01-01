"""касса МойСклад: привязка контрагента, вид сертификата, документы продажи

Revision ID: 073_moysklad_loyalty
Revises: 072_loyalty_wallet
Create Date: 2027-01-01
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "073_moysklad_loyalty"
down_revision: Union[str, None] = "072_loyalty_wallet"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "loyalty_accounts",
        sa.Column("ms_counterparty_id", sa.String(length=36), nullable=True),
    )
    op.create_index(
        "uq_loyalty_accounts_ms_counterparty_id",
        "loyalty_accounts",
        ["ms_counterparty_id"],
        unique=True,
        postgresql_where=sa.text("ms_counterparty_id IS NOT NULL"),
    )
    op.drop_constraint("ck_bonus_grants_source", "bonus_grants", type_="check")
    op.create_check_constraint(
        "ck_bonus_grants_source",
        "bonus_grants",
        "source IN ('giftcard', 'mcp', 'moysklad', 'certificate')",
    )
    op.add_column(
        "gift_certificates",
        sa.Column("kind", sa.String(length=16), nullable=True),
    )
    op.create_check_constraint(
        "ck_gift_certificates_kind",
        "gift_certificates",
        "kind IS NULL OR kind IN ('paid', 'marketing')",
    )
    op.execute(
        """
        UPDATE gift_certificates
        SET kind = 'marketing'
        WHERE id IN (
            SELECT welcome_gift_cert_id
            FROM users
            WHERE welcome_gift_cert_id IS NOT NULL
        )
        """
    )
    op.create_table(
        "loyalty_pos_documents",
        sa.Column("id", sa.String(length=26), primary_key=True),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("external_id", sa.String(length=64), nullable=False),
        sa.Column("sale_id", sa.String(length=26), nullable=True),
        sa.Column("account_id", sa.String(length=26), nullable=True),
        sa.Column("retail_store_id", sa.String(length=36), nullable=False),
        sa.Column("eligible_kopecks", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("bonus_requested", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("bonus_applied", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("issue", sa.Text(), nullable=True),
        sa.Column("payload", sa.JSON(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("kind IN ('SALE', 'RETURN')", name="ck_loyalty_pos_documents_kind"),
        sa.UniqueConstraint("kind", "external_id", name="uq_loyalty_pos_documents_kind_external"),
        sa.ForeignKeyConstraint(
            ["sale_id"],
            ["loyalty_pos_documents.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["loyalty_accounts.id"],
            ondelete="RESTRICT",
        ),
    )
    op.create_index("ix_loyalty_pos_documents_sale_id", "loyalty_pos_documents", ["sale_id"])
    op.create_index("ix_loyalty_pos_documents_account_id", "loyalty_pos_documents", ["account_id"])


def downgrade() -> None:
    op.drop_index("ix_loyalty_pos_documents_account_id", table_name="loyalty_pos_documents")
    op.drop_index("ix_loyalty_pos_documents_sale_id", table_name="loyalty_pos_documents")
    op.drop_table("loyalty_pos_documents")
    op.drop_constraint("ck_gift_certificates_kind", "gift_certificates", type_="check")
    op.drop_column("gift_certificates", "kind")
    op.drop_constraint("ck_bonus_grants_source", "bonus_grants", type_="check")
    op.create_check_constraint(
        "ck_bonus_grants_source",
        "bonus_grants",
        "source IN ('giftcard', 'mcp')",
    )
    op.drop_index("uq_loyalty_accounts_ms_counterparty_id", table_name="loyalty_accounts")
    op.drop_column("loyalty_accounts", "ms_counterparty_id")
