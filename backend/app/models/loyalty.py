"""Кошелёк лояльности: счёт клиента, начисления бонусов и журнал операций."""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import JSON

from app.database import Base

GRANT_SOURCES = ("giftcard", "mcp", "moysklad", "certificate")
OPERATION_KINDS = ("GRANT", "SPEND", "RETURN", "CANCEL")
DISCOUNT_PERCENTS = (5, 10, 15)
CLIENT_SEXES = ("MALE", "FEMALE")


class LoyaltyAccount(Base):
    __tablename__ = "loyalty_accounts"
    __table_args__ = (
        CheckConstraint(
            "discount_percent IS NULL OR discount_percent IN (5, 10, 15)",
            name="ck_loyalty_accounts_discount",
        ),
        CheckConstraint(
            "sex IS NULL OR sex IN ('MALE', 'FEMALE')",
            name="ck_loyalty_accounts_sex",
        ),
        Index(
            "uq_loyalty_accounts_ms_counterparty_id",
            "ms_counterparty_id",
            unique=True,
            postgresql_where=text("ms_counterparty_id IS NOT NULL"),
            sqlite_where=text("ms_counterparty_id IS NOT NULL"),
        ),
    )

    id: Mapped[str] = mapped_column(String(26), primary_key=True)
    phone: Mapped[str] = mapped_column(String(16), unique=True, nullable=False)
    name: Mapped[str | None] = mapped_column(String(256), nullable=True)
    last_name: Mapped[str | None] = mapped_column(String(256), nullable=True)
    discount_percent: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    ms_counterparty_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    sex: Mapped[str | None] = mapped_column(String(16), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    purchase_profile: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    profile_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    grants: Mapped[list["BonusGrant"]] = relationship(
        back_populates="account",
        order_by="BonusGrant.issued_on, BonusGrant.id",
    )


class BonusGrant(Base):
    __tablename__ = "bonus_grants"
    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_bonus_grants_amount"),
        CheckConstraint(
            "remaining >= 0 AND remaining <= amount",
            name="ck_bonus_grants_remaining",
        ),
        CheckConstraint(
            "source IN ('giftcard', 'mcp', 'moysklad', 'certificate')",
            name="ck_bonus_grants_source",
        ),
        Index(
            "uq_bonus_grants_account_campaign_active",
            "account_id",
            "campaign",
            unique=True,
            postgresql_where=text("campaign IS NOT NULL AND cancelled_at IS NULL"),
            sqlite_where=text("campaign IS NOT NULL AND cancelled_at IS NULL"),
        ),
        Index("ix_bonus_grants_account_id", "account_id"),
    )

    id: Mapped[str] = mapped_column(String(26), primary_key=True)
    account_id: Mapped[str] = mapped_column(
        String(26),
        ForeignKey("loyalty_accounts.id", ondelete="RESTRICT"),
        nullable=False,
    )
    amount: Mapped[int] = mapped_column(Integer, nullable=False)
    remaining: Mapped[int] = mapped_column(Integer, nullable=False)
    issued_on: Mapped[date] = mapped_column(Date, nullable=False)
    expires_on: Mapped[date] = mapped_column(Date, nullable=False)
    campaign: Mapped[str | None] = mapped_column(String(128), nullable=True)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    employee: Mapped[str | None] = mapped_column(String(128), nullable=True)
    source: Mapped[str] = mapped_column(String(16), nullable=False)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    account: Mapped[LoyaltyAccount] = relationship(back_populates="grants")
    operations: Mapped[list["BonusOperation"]] = relationship(
        back_populates="grant",
        order_by="BonusOperation.created_at, BonusOperation.id",
    )


class BonusOperation(Base):
    __tablename__ = "bonus_operations"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('GRANT', 'SPEND', 'RETURN', 'CANCEL')",
            name="ck_bonus_operations_kind",
        ),
        Index(
            "uq_bonus_operations_grant_kind_sale",
            "grant_id",
            "kind",
            "sale_ref",
            unique=True,
            postgresql_where=text("sale_ref IS NOT NULL"),
            sqlite_where=text("sale_ref IS NOT NULL"),
        ),
        Index("ix_bonus_operations_grant_id", "grant_id"),
    )

    id: Mapped[str] = mapped_column(String(26), primary_key=True)
    grant_id: Mapped[str] = mapped_column(
        String(26),
        ForeignKey("bonus_grants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    delta: Mapped[int] = mapped_column(Integer, nullable=False)
    sale_ref: Mapped[str | None] = mapped_column(String(64), nullable=True)
    employee: Mapped[str | None] = mapped_column(String(128), nullable=True)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    grant: Mapped[BonusGrant] = relationship(back_populates="operations")
