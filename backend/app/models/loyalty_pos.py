"""Документы кассы МойСклад: продажа и возврат для идемпотентности LoyaltyAPI."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import JSON

from app.database import Base

POS_DOCUMENT_KINDS = ("SALE", "RETURN")


class LoyaltyPosDocument(Base):
    __tablename__ = "loyalty_pos_documents"
    __table_args__ = (
        CheckConstraint("kind IN ('SALE', 'RETURN')", name="ck_loyalty_pos_documents_kind"),
        UniqueConstraint("kind", "external_id", name="uq_loyalty_pos_documents_kind_external"),
        Index("ix_loyalty_pos_documents_sale_id", "sale_id"),
        Index("ix_loyalty_pos_documents_account_id", "account_id"),
    )

    id: Mapped[str] = mapped_column(String(26), primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    external_id: Mapped[str] = mapped_column(String(64), nullable=False)
    sale_id: Mapped[str | None] = mapped_column(
        String(26),
        ForeignKey("loyalty_pos_documents.id", ondelete="RESTRICT"),
        nullable=True,
    )
    account_id: Mapped[str | None] = mapped_column(
        String(26),
        ForeignKey("loyalty_accounts.id", ondelete="RESTRICT"),
        nullable=True,
    )
    retail_store_id: Mapped[str] = mapped_column(String(36), nullable=False)
    eligible_kopecks: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    bonus_requested: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    bonus_applied: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    issue: Mapped[str | None] = mapped_column(Text, nullable=True)
    payload: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
