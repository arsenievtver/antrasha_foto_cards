"""Клиенты кошелька из МойСклад: вечерний добор карточек и снимок покупок.

Создание контрагента в справочнике МойСклад само к нам не приходит.
Касса шлёт POST только когда покупателя заводят на точке с включённой лояльностью.
"""

from __future__ import annotations

import logging
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.loyalty import LoyaltyAccount
from app.services.loyalty import get_or_create_account
from app.services.loyalty_rules import TZ, moscow_today
from app.services.moysklad_loyalty import _bind_counterparty
from app.services.weekly_insight.fetch import MsFetcher
from app.services.weekly_insight.parse import gender_of
from app.utils.phone import normalize_ru_phone
from app.services.warehouse_analytics.ms_client import MoySkladAnalyticsClient

log = logging.getLogger("app.loyalty_client_sync")

PURCHASE_MONTHS = 24
_last_sync_day: date | None = None


def _sex(value: Any) -> str | None:
    text = str(value or "").strip().upper()
    if text in {"MALE", "FEMALE"}:
        return text
    return None


def _split_name(row: dict) -> tuple[str | None, str | None]:
    first = str(row.get("legalFirstName") or "").strip() or None
    last = str(row.get("legalLastName") or "").strip() or None
    if first or last:
        return first, last
    full = str(row.get("name") or "").strip()
    if not full:
        return None, None
    parts = full.split()
    if len(parts) == 1:
        return parts[0], None
    return parts[0], " ".join(parts[1:])


def _apply_identity(account: LoyaltyAccount, row: dict) -> None:
    first, last = _split_name(row)
    if first and not account.name:
        account.name = first[:256]
    if last and not account.last_name:
        account.last_name = last[:256]
    sex = _sex(row.get("sex"))
    if sex and not account.sex:
        account.sex = sex


def sync_counterparties(db: Session, rows: list[dict]) -> dict:
    created = 0
    updated = 0
    skipped_no_phone = 0
    phone_conflicts = 0
    seen_phones: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        if str(row.get("companyType") or "individual") != "individual":
            continue
        if row.get("archived"):
            continue
        phone = normalize_ru_phone(str(row.get("phone") or ""))
        if not phone:
            skipped_no_phone += 1
            continue
        if phone in seen_phones:
            phone_conflicts += 1
            continue
        seen_phones.add(phone)
        before = db.scalar(select(LoyaltyAccount.id).where(LoyaltyAccount.phone == phone))
        first, last = _split_name(row)
        account = get_or_create_account(db, phone, name=first, last_name=last)
        _apply_identity(account, row)
        ms_id = str(row.get("id") or "").strip()
        if ms_id:
            _bind_counterparty(
                db,
                account,
                {"meta": {"id": ms_id, "href": f"/entity/counterparty/{ms_id}"}},
            )
        if before is None:
            created += 1
        else:
            updated += 1
    db.flush()
    return {
        "created": created,
        "updated": updated,
        "skipped_no_phone": skipped_no_phone,
        "phone_conflicts": phone_conflicts,
        "seen": len(seen_phones),
    }


def _buy_gender(counts: Counter) -> str | None:
    men = counts.get("M", 0)
    women = counts.get("W", 0)
    if men and women:
        return "both"
    if men:
        return "men"
    if women:
        return "women"
    return None


def refresh_purchase_profiles(db: Session, lines: list[dict], catalog: dict[str, dict]) -> int:
    by_agent: dict[str, list[dict]] = defaultdict(list)
    by_phone: dict[str, list[dict]] = defaultdict(list)
    for line in lines:
        agent_id = str(line.get("agent_id") or "").strip().lower()
        phone = normalize_ru_phone(str(line.get("agent_phone") or ""))
        if agent_id:
            by_agent[agent_id].append(line)
        if phone:
            by_phone[phone].append(line)

    accounts = list(db.scalars(select(LoyaltyAccount)).all())
    touched = 0
    now = datetime.now(timezone.utc)
    for account in accounts:
        account.profile_synced_at = now
        rows = []
        if account.ms_counterparty_id:
            rows = by_agent.get(account.ms_counterparty_id.lower(), [])
        if not rows:
            rows = by_phone.get(account.phone, [])
        if not rows:
            continue
        brands: Counter = Counter()
        sizes: dict[tuple[str, str], Counter] = defaultdict(Counter)
        genders: Counter = Counter()
        last_visit = None
        for line in rows:
            product = catalog.get(str(line.get("product_id") or "").lower()) or {}
            brand = product.get("brand")
            if brand:
                brands[str(brand)] += float(line.get("qty") or 0)
            gender = product.get("gender") or gender_of(str(product.get("path") or ""))
            if gender in {"M", "W"}:
                genders[gender] += float(line.get("qty") or 0)
            category = str(product.get("category") or "").strip()
            size = str(line.get("size") or "").strip()
            if gender in {"M", "W"} and category and size:
                sizes[(gender, category)][size] += float(line.get("qty") or 0)
            day = str(line.get("day") or "")[:10]
            if day and (last_visit is None or day > last_visit):
                last_visit = day
        account.purchase_profile = {
            "buy_gender": _buy_gender(genders),
            "brands": [name for name, _qty in brands.most_common(5)],
            "sizes": {
                f"{'муж' if gender == 'M' else 'жен'} {category}": counter.most_common(1)[0][0]
                for (gender, category), counter in sizes.items()
            },
            "last_visit": last_visit,
        }
        account.profile_synced_at = now
        touched += 1
    db.flush()
    return touched


def fetch_individual_counterparties(client: MoySkladAnalyticsClient) -> list[dict]:
    fetcher = MsFetcher(client)
    return fetcher.rows_all(
        "/entity/counterparty",
        {"filter": "companyType=individual;archived=false"},
        page=1000,
    )


def run_client_sync(db: Session, settings) -> dict:
    token = str(settings.moysklad_token or "").strip()
    if not token:
        raise RuntimeError("Не задан MOYSKLAD_TOKEN")
    client = MoySkladAnalyticsClient(token, timeout=120.0)
    try:
        rows = fetch_individual_counterparties(client)
        identity = sync_counterparties(db, rows)
        db.commit()
        fetcher = MsFetcher(client)
        catalog = fetcher.catalog()
        today = moscow_today()
        start = today - timedelta(days=PURCHASE_MONTHS * 30)
        lines = fetcher.sales(start, today, catalog)
        profiles = refresh_purchase_profiles(db, lines, catalog)
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        client.close()
    result = {**identity, "profiles": profiles, "counterparties": len(rows)}
    log.info(
        "loyalty clients sync: seen=%s created=%s updated=%s profiles=%s",
        result["seen"],
        result["created"],
        result["updated"],
        result["profiles"],
    )
    return result


def sync_due(db: Session, settings, now: datetime | None = None) -> bool:
    global _last_sync_day
    if not settings.loyalty_client_sync_enabled or not settings.moysklad_configured:
        return False
    moment = now or datetime.now(TZ)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=TZ)
    local = moment.astimezone(TZ)
    if local.hour < int(settings.loyalty_client_sync_hour):
        return False
    if _last_sync_day == local.date():
        return False
    latest = db.scalar(select(func.max(LoyaltyAccount.profile_synced_at)))
    if latest is not None:
        if latest.tzinfo is None:
            latest = latest.replace(tzinfo=timezone.utc)
        if latest.astimezone(TZ).date() == local.date() and local.hour >= int(settings.loyalty_client_sync_hour):
            # Уже был снимок сегодня вечером.
            if latest.astimezone(TZ).hour >= int(settings.loyalty_client_sync_hour):
                _last_sync_day = local.date()
                return False
    return True


def run_scheduled_if_due(settings) -> None:
    global _last_sync_day
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        if not sync_due(db, settings):
            return
        run_client_sync(db, settings)
        _last_sync_day = moscow_today()
    finally:
        db.close()
