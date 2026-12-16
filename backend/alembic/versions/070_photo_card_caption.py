"""подпись кадра на фото ленты

Виды вещей без артикула и без марки. На кадрах Transit от 11 декабря 2026
подпись уже известна: одно фото на несколько позиций, в ленте одна карточка.

Revision ID: 070_photo_card_caption
Revises: 069_brand_moysklad_id_alt
Create Date: 2026-12-16
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "070_photo_card_caption"
down_revision: Union[str, None] = "069_brand_moysklad_id_alt"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# moy_sklad_id первой вещи кадра → подпись всего кадра.
_DEC11_CAPTIONS = {
    "d916a3e6-f532-11f1-0a80-1bfe000717eb": "Жакет",
    "b8da6e10-f47f-11f1-0a80-1661000c9ee0": "Брюки и кардиган",
    "7ee3bf21-f47f-11f1-0a80-033900210f81": "Рубашка",
    "b9cf3873-f47f-11f1-0a80-1661000c9f21": "Шарф",
    "b9eb7bcf-f47f-11f1-0a80-1661000c9f2a": "Шарф",
    "7ce203d1-f47f-11f1-0a80-033900210ee4": "Кофта",
    "7d23c316-f47f-11f1-0a80-033900210ef8": "Кофта и брюки",
    "7e0e615c-f47f-11f1-0a80-033900210f40": "Куртка и брюки",
    "7e52dc1a-f47f-11f1-0a80-033900210f4f": "Брюки",
    "7d9e5654-f47f-11f1-0a80-033900210f1d": "Брюки",
    "7e8dd424-f47f-11f1-0a80-033900210f63": "Куртка",
    "7f0d16af-f47f-11f1-0a80-033900210f90": "Пальто",
    "7eba49eb-f47f-11f1-0a80-033900210f72": "Пиджак",
    "b964bc70-f47f-11f1-0a80-1661000c9f08": "Пальто",
    "b9325730-f47f-11f1-0a80-1661000c9ef9": "Жакет",
    "b7dc344f-f47f-11f1-0a80-1661000c9e86": "Пиджак, брюки и лонгслив",
    "b89a32ff-f47f-11f1-0a80-1661000c9ecc": "Брюки и джемпер",
    "b7b3110c-f47f-11f1-0a80-1661000c9e7c": "Джемпер и жилет",
    "ba67a0b8-f47f-11f1-0a80-1661000c9f56": "Жакет и брюки",
}


def upgrade() -> None:
    op.add_column("photos", sa.Column("card_caption", sa.String(length=160), nullable=True))
    stmt = sa.text(
        """
        UPDATE photos
        SET card_caption = :caption
        WHERE moy_sklad_id = :ms_id
          AND created_at >= TIMESTAMPTZ '2026-12-11 00:00:00+00'
          AND created_at < TIMESTAMPTZ '2026-12-12 00:00:00+00'
          AND card_caption IS NULL
        """
    )
    for ms_id, caption in _DEC11_CAPTIONS.items():
        op.execute(stmt.bindparams(caption=caption, ms_id=ms_id))


def downgrade() -> None:
    op.drop_column("photos", "card_caption")
