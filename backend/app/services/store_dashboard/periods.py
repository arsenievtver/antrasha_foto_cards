"""Границы периодов дашборда: день, неделя, месяц, сезон, год."""

from __future__ import annotations

import calendar
from datetime import date, timedelta

from app.services.weekly_insight.compute import season_bounds

PERIODS = ("day", "week", "month", "season", "year")
BROWSABLE = ("day", "week", "month", "season", "year")
HISTORY_YEARS = 3
WEEKDAYS_RU = ("пн", "вт", "ср", "чт", "пт", "сб", "вс")
MONTHS_RU = ("янв", "фев", "мар", "апр", "май", "июн", "июл", "авг", "сен", "окт", "ноя", "дек")


def year_back(d: date) -> date:
    try:
        return d.replace(year=d.year - 1)
    except ValueError:
        return d.replace(year=d.year - 1, day=28)


def week_monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def month_end(d: date) -> date:
    return date(d.year, d.month, calendar.monthrange(d.year, d.month)[1])


def period_bounds(period: str, today: date, on: date | None = None) -> tuple[date, date]:
    """Текущий период или период, в который попадает дата on."""
    if period not in PERIODS:
        raise ValueError(f"Неизвестный период: {period}")
    anchor = min(on, today) if on and period in BROWSABLE else today
    if period == "day":
        return anchor, anchor
    if period == "week":
        start = week_monday(anchor)
        return start, min(start + timedelta(days=6), today)
    if period == "month":
        return date(anchor.year, anchor.month, 1), min(month_end(anchor), today)
    if period == "season":
        start, code = season_bounds(anchor)
        last = date(start.year + 1, 1, 31) if code.startswith("ОЗ") else date(start.year, 7, 31)
        return start, min(last, today)
    start = date(anchor.year, 1, 1)
    return start, min(date(anchor.year, 12, 31), today)


def is_past(period: str, today: date, on: date | None) -> bool:
    return period_bounds(period, today, on)[0] < period_bounds(period, today)[0]


def appg_bounds(start: date, end: date) -> tuple[date, date]:
    a, b = year_back(start), year_back(end)
    if start.day == 1 and end == month_end(start):
        b = month_end(a)
    return a, b


def chart_points(period: str, start: date, end: date) -> list[tuple[str, date, date]]:
    """Точки графика: подпись и границы. Вид зависит от периода, как у Whoop."""
    if period == "day":
        return []
    out = []
    d = start
    while d <= end:
        if period == "week":
            label = WEEKDAYS_RU[d.weekday()]
        elif period == "month":
            label = str(d.day)
        else:
            label = MONTHS_RU[d.month - 1] if d.day == 1 or d == start else ""
        out.append((label, d, d))
        d += timedelta(days=1)
    return out


def history_from(today: date) -> date:
    return date(today.year - HISTORY_YEARS, 1, 1)
