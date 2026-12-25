"""Границы периодов дашборда: день, неделя, месяц, сезон, год."""

from __future__ import annotations

from datetime import date, timedelta

from app.services.weekly_insight.compute import season_bounds

PERIODS = ("day", "week", "month", "season", "year")
HISTORY_DAYS = 800
CARD_DISCOUNT_MAX = 20
WEEKDAYS_RU = ("пн", "вт", "ср", "чт", "пт", "сб", "вс")
MONTHS_RU = ("янв", "фев", "мар", "апр", "май", "июн", "июл", "авг", "сен", "окт", "ноя", "дек")


def year_back(d: date) -> date:
    try:
        return d.replace(year=d.year - 1)
    except ValueError:
        return d.replace(year=d.year - 1, day=28)


def week_monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def period_bounds(period: str, today: date) -> tuple[date, date]:
    if period == "day":
        return today, today
    if period == "week":
        return week_monday(today), today
    if period == "month":
        return date(today.year, today.month, 1), today
    if period == "season":
        start, _code = season_bounds(today)
        return start, today
    if period == "year":
        return date(today.year, 1, 1), today
    raise ValueError(f"Неизвестный период: {period}")


def appg_bounds(start: date, end: date) -> tuple[date, date]:
    return year_back(start), year_back(end)


def same_span_weeks_back(start: date, end: date, weeks: int) -> list[tuple[date, date]]:
    delta = timedelta(days=7 * weeks)
    return [(start - delta, end - delta)]


def baseline_spans(period: str, start: date, end: date) -> list[tuple[date, date]]:
    """День и неделя — те же отрезки 8 прошлых недель. Остальное — те же даты год назад."""
    if period in ("day", "week"):
        return [(start - timedelta(days=7 * k), end - timedelta(days=7 * k)) for k in range(1, 9)]
    return [appg_bounds(start, end)]


def chart_points(period: str, today: date) -> list[tuple[str, date, date]]:
    """Точки графика: подпись и границы. Вид зависит от периода, как у Whoop."""
    if period == "day":
        out = []
        for i in range(6, -1, -1):
            d = today - timedelta(days=i)
            out.append((WEEKDAYS_RU[d.weekday()], d, d))
        return out
    if period == "week":
        out = []
        d = week_monday(today)
        while d <= today:
            out.append((WEEKDAYS_RU[d.weekday()], d, d))
            d += timedelta(days=1)
        return out
    if period == "month":
        start = date(today.year, today.month, 1)
        out = []
        d = start
        while d <= today:
            out.append((str(d.day), d, d))
            d += timedelta(days=1)
        return out
    if period == "season":
        start, _code = season_bounds(today)
        out = []
        d = start
        while d <= today:
            label = MONTHS_RU[d.month - 1] if d.day == 1 or d == start else ""
            out.append((label, d, d))
            d += timedelta(days=1)
        return out
    start = date(today.year, 1, 1)
    out = []
    d = start
    while d <= today:
        label = MONTHS_RU[d.month - 1] if d.day == 1 else ""
        out.append((label, d, d))
        d += timedelta(days=1)
    return out


def history_from(today: date) -> date:
    return today - timedelta(days=HISTORY_DAYS)
