"""профиль клиента кошелька: пол, заметки и снимок покупок

Revision ID: 074_loyalty_client_profile
Revises: 073_moysklad_loyalty
Create Date: 2027-01-01
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "074_loyalty_client_profile"
down_revision: Union[str, None] = "073_moysklad_loyalty"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("loyalty_accounts", sa.Column("sex", sa.String(length=16), nullable=True))
    op.add_column("loyalty_accounts", sa.Column("notes", sa.Text(), nullable=True))
    op.add_column("loyalty_accounts", sa.Column("purchase_profile", sa.JSON(), nullable=True))
    op.add_column(
        "loyalty_accounts",
        sa.Column("profile_synced_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_check_constraint(
        "ck_loyalty_accounts_sex",
        "loyalty_accounts",
        "sex IS NULL OR sex IN ('MALE', 'FEMALE')",
    )
    op.execute(
        """
        CREATE INDEX ix_loyalty_accounts_notes_fts
        ON loyalty_accounts
        USING gin (to_tsvector('russian', coalesce(notes, '')))
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_loyalty_accounts_notes_fts")
    op.drop_constraint("ck_loyalty_accounts_sex", "loyalty_accounts", type_="check")
    op.drop_column("loyalty_accounts", "profile_synced_at")
    op.drop_column("loyalty_accounts", "purchase_profile")
    op.drop_column("loyalty_accounts", "notes")
    op.drop_column("loyalty_accounts", "sex")
