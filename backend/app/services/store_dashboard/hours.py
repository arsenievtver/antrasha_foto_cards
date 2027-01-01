"""Часы бутика: когда в МойСклад могут появиться новые чеки."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Moscow")
WEEKDAY_HOURS = (time(10, 30), time(19, 30))
WEEKEND_HOURS = (time(11, 0), time(18, 0))
# Чеки пробивают и после закрытия.
CLOSE_GRACE = timedelta(minutes=45)
# Планировщик просыпается раз в 5 минут, с порогом 9 минут обновление выходит раз в 10.
LIVE_EVERY = timedelta(minutes=9)


def sales_window(day: date) -> tuple[datetime, datetime]:
    opens, closes = WEEKEND_HOURS if day.weekday() >= 5 else WEEKDAY_HOURS
    return datetime.combine(day, opens, TZ), datetime.combine(day, closes, TZ) + CLOSE_GRACE


def live_due(last: datetime, now: datetime) -> bool:
    """В часы бутика — раз в 10 минут, после закрытия — один последний раз."""
    opens, closes = sales_window(now.astimezone(TZ).date())
    last_aware = last if last.tzinfo else last.replace(tzinfo=TZ)
    now_aware = now if now.tzinfo else now.replace(tzinfo=TZ)
    return now_aware >= opens and last_aware < closes and now_aware - last_aware >= LIVE_EVERY
