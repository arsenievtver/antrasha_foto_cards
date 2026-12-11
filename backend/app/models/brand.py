import uuid
from datetime import datetime

from sqlalchemy import DateTime, String, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class Brand(Base):
    """Бренд одежды — отдельно от тегов каталога; привязка к фото через Photo.brand_id."""

    __tablename__ = "brands"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    name: Mapped[str] = mapped_column(String(200), unique=True, nullable=False, index=True)
    # Id контрагентов-поставщиков в МойСклад. В складе жен и муж часто две карточки,
    # в приложении это один бренд. Имя только подсказывает, связь — по этим id.
    moysklad_id: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True)
    moysklad_id_alt: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    photos = relationship("Photo", back_populates="brand_row")
    ingest_jobs = relationship("AiIngestJob", back_populates="brand")
    orders = relationship("BrandOrder", back_populates="brand")
    payments = relationship("Payment", back_populates="brand")
    shipments = relationship("Shipment", back_populates="brand")
