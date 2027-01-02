"""Установка решения МойСклад и одноразовые JWT Vendor API."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base

VENDOR_STATUSES = ("SettingsRequired", "Activated", "Suspended", "Uninstalled")


class MoyskladVendorInstall(Base):
    __tablename__ = "moysklad_vendor_installs"
    __table_args__ = (UniqueConstraint("app_id", "account_id", name="uq_moysklad_vendor_installs_app_account"),)

    id: Mapped[str] = mapped_column(String(26), primary_key=True)
    app_id: Mapped[str] = mapped_column(String(36), nullable=False)
    account_id: Mapped[str] = mapped_column(String(36), nullable=False)
    app_uid: Mapped[str | None] = mapped_column(String(128), nullable=True)
    account_name: Mapped[str | None] = mapped_column(String(256), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    access_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    loyalty_connected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class MoyskladVendorJwt(Base):
    __tablename__ = "moysklad_vendor_jwts"

    jti: Mapped[str] = mapped_column(String(128), primary_key=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
