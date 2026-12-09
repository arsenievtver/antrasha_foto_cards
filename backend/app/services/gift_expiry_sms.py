"""Одно SMS, когда до последнего дня сертификата осталось не больше недели.

Окно отправки — с 10:00 до 18:00 по Москве. Дата в тексте — последний день,
когда сертификат ещё действует: срок в базе — это первое утро, когда он уже не действует.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.database import SessionLocal
from app.models.gift_certificate import GiftCertificate, GiftCertificateStatus
from app.services.gift_certificates import send_text_sms
from app.utils.phone import normalize_ru_phone

log = logging.getLogger("app.gift_expiry_sms")

TZ = ZoneInfo("Europe/Moscow")
WITHIN_DAYS = 7
HOUR_FROM = 10
HOUR_UNTIL = 18
PAUSE_SECONDS = 1.0
TEXT = "{when} срок действия Вашего сертификата заканчивается. antrasha.ru"


@dataclass
class ExpiryReminder:
    phone: str
    text: str
    certificates: list[GiftCertificate]


def last_valid_day(cert: GiftCertificate) -> date | None:
    if cert.indefinite or cert.created_at is None or not cert.period or cert.period < 1:
        return None
    return cert.created_at + timedelta(days=int(cert.period) - 1)


def reminder_text(last_day: date) -> str:
    return TEXT.format(when=last_day.strftime("%d.%m"))


def in_send_window(now: datetime) -> bool:
    local = now.astimezone(TZ) if now.tzinfo else now.replace(tzinfo=TZ)
    return HOUR_FROM <= local.hour < HOUR_UNTIL


def is_due(cert: GiftCertificate, today: date) -> bool:
    if cert.status != GiftCertificateStatus.ACTIVE.value:
        return False
    if cert.expiry_sms_sent_at is not None:
        return False
    if cert.amount is None or cert.amount <= 0:
        return False
    last = last_valid_day(cert)
    if last is None:
        return False
    days_left = (last - today).days
    return 0 <= days_left <= WITHIN_DAYS


def plan_reminders(certs: list[GiftCertificate], today: date) -> list[ExpiryReminder]:
    grouped: dict[str, list[GiftCertificate]] = {}
    for cert in certs:
        if not is_due(cert, today):
            continue
        phone = normalize_ru_phone(cert.phone)
        if not phone:
            log.warning("gift_expiry_sms: пропуск %s, телефон не разобран", cert.code)
            continue
        grouped.setdefault(phone, []).append(cert)
    plans: list[ExpiryReminder] = []
    for phone in sorted(grouped):
        rows = grouped[phone]
        last_days = [day for row in rows if (day := last_valid_day(row))]
        plans.append(ExpiryReminder(phone=phone, text=reminder_text(min(last_days)), certificates=rows))
    return plans


def run_expiry_sms_if_due(
    settings: Settings,
    *,
    now: datetime | None = None,
    session_factory=SessionLocal,
    pause_seconds: float = PAUSE_SECONDS,
) -> dict | None:
    if not settings.gift_expiry_sms_enabled or not settings.mts_sms_enabled:
        return None
    moment = now or datetime.now(TZ)
    local = moment.astimezone(TZ) if moment.tzinfo else moment.replace(tzinfo=TZ)
    if not in_send_window(local):
        return None

    db: Session = session_factory()
    try:
        certs = list(
            db.scalars(
                select(GiftCertificate).where(
                    GiftCertificate.status == GiftCertificateStatus.ACTIVE.value,
                    GiftCertificate.indefinite.is_(False),
                    GiftCertificate.expiry_sms_sent_at.is_(None),
                    GiftCertificate.amount > 0,
                )
            ).all()
        )
        plans = plan_reminders(certs, local.date())
        sent_count = 0
        errors: list[dict] = []
        for index, plan in enumerate(plans):
            result = send_text_sms(plan.phone, plan.text)
            if result.get("sent"):
                stamp = datetime.now(timezone.utc)
                for cert in plan.certificates:
                    cert.expiry_sms_sent_at = stamp
                db.commit()
                sent_count += 1
                log.info("gift_expiry_sms: %s %s", plan.phone, result.get("sms_id"))
            else:
                db.rollback()
                errors.append({"phone": plan.phone, "error": result.get("error") or "не отправлено"})
                log.warning("gift_expiry_sms: не ушло %s: %s", plan.phone, result.get("error"))
            if pause_seconds and index + 1 < len(plans):
                time.sleep(pause_seconds)
        if sent_count or errors:
            log.info("gift_expiry_sms: отправлено %s, ошибок %s", sent_count, len(errors))
        return {"sent_count": sent_count, "error_count": len(errors), "errors": errors}
    finally:
        db.close()
