"""второй id поставщика МойСклад у бренда

Жен и муж в МойСклад — две карточки поставщика, в приложении один бренд.
Колонка только на brands: очередь кадров и файлы фото не меняются.

Revision ID: 069_brand_moysklad_id_alt
Revises: 068_gift_certificate_expiry_sms
Create Date: 2026-12-11
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "069_brand_moysklad_id_alt"
down_revision: Union[str, None] = "068_gift_certificate_expiry_sms"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("brands", sa.Column("moysklad_id_alt", sa.String(length=64), nullable=True))
    op.create_index("ix_brands_moysklad_id_alt", "brands", ["moysklad_id_alt"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_brands_moysklad_id_alt", table_name="brands")
    op.drop_column("brands", "moysklad_id_alt")
