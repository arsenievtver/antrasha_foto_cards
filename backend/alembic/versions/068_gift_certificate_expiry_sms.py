"""Напоминание SMS о сроке подарочного сертификата

Revision ID: 068_gift_certificate_expiry_sms
Revises: 067_collection_linked_products
Create Date: 2026-12-09
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "068_gift_certificate_expiry_sms"
down_revision: Union[str, None] = "067_collection_linked_products"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "gift_certificates",
        sa.Column("expiry_sms_sent_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("gift_certificates", "expiry_sms_sent_at")
