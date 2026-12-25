"""Сборка дневных рядов и ответа дашборда по выбранному периоду."""

from __future__ import annotations

import statistics
from collections import defaultdict
from datetime import date, timedelta
from typing import Any, Iterable

from app.services.store_dashboard.periods import (
    CARD_DISCOUNT_MAX,
    MONTHS_RU,
    appg_bounds,
    baseline_spans,
    chart_points,
    period_bounds,
)
from app.services.weekly_insight.compute import season_bounds


def _d(s: str) -> date:
    return date.fromisoformat(s[:10])


def _r(x: float | None, nd: int = 0) -> float | int | None:
    if x is None:
        return None
    return round(x, nd) if nd else int(round(x))


def _pct(part: float, whole: float, nd: int = 1) -> float | None:
    return round(part / whole * 100, nd) if whole else None


def _change(cur: float | None, base: float | None) -> float | None:
    if cur is None or not base:
        return None
    return round((cur / base - 1) * 100, 1)


def _median(values: list[float]) -> float | None:
    return float(statistics.median(values)) if values else None


def build_days(sales: list[dict], returns: list[dict], demands: list[dict]) -> list[dict]:
    days: dict[str, dict] = {}

    def row(day: str) -> dict:
        return days.setdefault(
            day,
            {
                "day": day,
                "sales": 0.0,
                "returns": 0.0,
                "checks": 0,
                "units": 0.0,
                "return_units": 0.0,
                "listed": 0.0,
                "markdown_units": 0.0,
                "check_sums": [],
                "buyers": {},
                "demand_sum": 0.0,
                "demand_count": 0,
            },
        )

    for s in sales:
        r = row(s["day"])
        r["sales"] += s["sum"]
        r["checks"] += 1
        r["units"] += s["units"]
        r["listed"] += s["listed"]
        r["markdown_units"] += s["markdown_units"]
        r["check_sums"].append(s["sum"])
        if s.get("agent_id"):
            r["buyers"][s["agent_id"]] = r["buyers"].get(s["agent_id"], 0) + s["sum"]
    for ret in returns:
        r = row(ret["day"])
        r["returns"] += ret["sum"]
        r["return_units"] += ret["units"]
    for dmd in demands:
        r = row(dmd["day"])
        r["demand_sum"] += dmd["sum"]
        r["demand_count"] += 1

    out = []
    for day in sorted(days):
        r = days[day]
        r["sales"] = round(r["sales"], 2)
        r["returns"] = round(r["returns"], 2)
        r["listed"] = round(r["listed"], 2)
        r["demand_sum"] = round(r["demand_sum"], 2)
        r["units"] = round(r["units"], 2)
        r["return_units"] = round(r["return_units"], 2)
        r["markdown_units"] = round(r["markdown_units"], 2)
        out.append(r)
    return out


def abc_segments(days: list[dict], end: date, window_days: int = 730) -> dict[str, str]:
    start = end - timedelta(days=window_days)
    rev: dict[str, float] = defaultdict(float)
    for row in days:
        d = _d(row["day"])
        if start <= d <= end:
            for cid, amount in (row.get("buyers") or {}).items():
                rev[cid] += amount
    ranked = sorted(rev, key=lambda k: -rev[k])
    if not ranked:
        return {}
    n_a = max(1, round(len(ranked) * 0.2))
    out = {}
    for i, cid in enumerate(ranked):
        out[cid] = "A" if i < n_a else ("B" if i < n_a * 2.5 else "C")
    return out


def first_seen(days: list[dict]) -> dict[str, str]:
    seen: dict[str, str] = {}
    for row in days:
        for cid in row.get("buyers") or {}:
            seen.setdefault(cid, row["day"])
    return seen


def _in_span(days: Iterable[dict], start: date, end: date) -> list[dict]:
    return [r for r in days if start <= _d(r["day"]) <= end]


def aggregate_span(days: list[dict], start: date, end: date, segments: dict[str, str], first: dict[str, str]) -> dict:
    rows = _in_span(days, start, end)
    sales = sum(r["sales"] for r in rows)
    returns = sum(r["returns"] for r in rows)
    revenue = sales - returns
    checks = sum(r["checks"] for r in rows)
    units = sum(r["units"] for r in rows) - sum(r["return_units"] for r in rows)
    listed = sum(r["listed"] for r in rows)
    markdown_units = sum(r["markdown_units"] for r in rows)
    sold_units = sum(r["units"] for r in rows)
    check_sums = [x for r in rows for x in r.get("check_sums") or []]
    buyers: dict[str, float] = defaultdict(float)
    for r in rows:
        for cid, amount in (r.get("buyers") or {}).items():
            buyers[cid] += amount
    new_buyers = [cid for cid in buyers if start <= _d(first.get(cid, "9999-01-01")) <= end]
    by_seg = {"A": 0.0, "B": 0.0, "C": 0.0, "U": 0.0}
    buyers_a = 0
    for cid, amount in buyers.items():
        seg = segments.get(cid, "C")
        by_seg[seg] = by_seg.get(seg, 0) + amount
        if seg == "A":
            buyers_a += 1
    named_rev = sum(buyers.values())
    unnamed = max(0.0, sales - named_rev)
    by_seg["U"] = unnamed
    demand_sum = sum(r["demand_sum"] for r in rows)
    demand_count = sum(r["demand_count"] for r in rows)
    return {
        "from": start.isoformat(),
        "to": end.isoformat(),
        "revenue": _r(revenue),
        "sales": _r(sales),
        "returns": _r(returns),
        "checks": checks,
        "units": _r(units),
        "avg_check": _r(revenue / checks) if checks else None,
        "median_check": _r(_median(check_sums)) if check_sums else None,
        "units_per_check": round(units / checks, 2) if checks else None,
        "avg_item": _r(revenue / units) if units else None,
        "avg_discount_pct": _pct(listed - sales, listed),
        "markdown_units_pct": _pct(markdown_units, sold_units),
        "buyers_named": len(buyers),
        "buyers_new": len(new_buyers),
        "buyers_a": buyers_a,
        "revenue_a": _r(by_seg["A"]),
        "segments": {
            "A": {"revenue": _r(by_seg["A"]), "share_pct": _pct(by_seg["A"], named_rev)},
            "B": {"revenue": _r(by_seg["B"]), "share_pct": _pct(by_seg["B"], named_rev)},
            "C": {"revenue": _r(by_seg["C"]), "share_pct": _pct(by_seg["C"], named_rev)},
        },
        "demand_revenue": _r(demand_sum),
        "demand_count": demand_count,
        "channels": {
            "boutique": _r(revenue),
            "demand": _r(demand_sum),
            "outlet": 0,
        },
    }


def _median_metrics(items: list[dict]) -> dict:
    if not items:
        return {}
    keys = [
        "revenue",
        "checks",
        "units",
        "avg_check",
        "median_check",
        "units_per_check",
        "avg_item",
        "avg_discount_pct",
        "markdown_units_pct",
        "buyers_named",
        "buyers_new",
        "buyers_a",
        "revenue_a",
        "demand_revenue",
    ]
    out: dict[str, Any] = {}
    for k in keys:
        vals = [float(it[k]) for it in items if it.get(k) is not None]
        med = _median(vals)
        if med is None:
            out[k] = None
        elif k in ("units_per_check", "avg_discount_pct", "markdown_units_pct"):
            out[k] = round(med, 2 if k == "units_per_check" else 1)
        else:
            out[k] = _r(med)
    return out


def _delta_block(cur: dict, base: dict | None) -> dict:
    if not base:
        return {}
    keys = [
        "revenue",
        "checks",
        "avg_check",
        "units_per_check",
        "avg_item",
        "avg_discount_pct",
        "markdown_units_pct",
        "buyers_a",
        "revenue_a",
        "demand_revenue",
    ]
    return {k: _change(cur.get(k), base.get(k)) for k in keys}


def diagnose(cur: dict, base: dict | None, profit: dict | None, profit_base: dict | None, period: str) -> dict:
    if not base or not base.get("revenue"):
        return {
            "tone": "neutral",
            "title": "Пока мало базы для сравнения",
            "text": "Соберите несколько недель продаж — тогда будет видно, что сдвинуло выручку.",
        }
    rev_ch = _change(cur.get("revenue"), base.get("revenue")) or 0
    checks_ch = _change(cur.get("checks"), base.get("checks"))
    item_ch = _change(cur.get("avg_item"), base.get("avg_item"))
    upc_ch = _change(cur.get("units_per_check"), base.get("units_per_check"))
    md = cur.get("markdown_units_pct") or 0
    md_base = base.get("markdown_units_pct") or 0
    margin = (profit or {}).get("margin_pct")
    margin_base = (profit_base or {}).get("margin_pct")
    reasons = []
    if checks_ch is not None and checks_ch <= -8:
        reasons.append("меньше чеков")
    if upc_ch is not None and upc_ch <= -8:
        reasons.append("меньше вещей в чеке")
    if item_ch is not None and item_ch <= -8:
        reasons.append("ниже цена вещи")
    if md - md_base >= 8:
        reasons.append("выше доля уценки")
    if margin is not None and margin_base is not None and margin - margin_base <= -3:
        reasons.append("маржа сжалась")
    if (cur.get("buyers_a") or 0) < (base.get("buyers_a") or 0) and period not in ("day",):
        reasons.append("меньше клиентов A")

    if rev_ch <= -8:
        tone = "danger"
        title = f"Выручка {rev_ch:+.0f}% к базе"
    elif rev_ch >= 8 and margin is not None and margin_base is not None and margin < margin_base - 3:
        tone = "warning"
        title = f"Выручка {rev_ch:+.0f}%, маржа слабее базы"
    elif rev_ch >= 8:
        tone = "success"
        title = f"Выручка {rev_ch:+.0f}% к базе"
    elif reasons:
        tone = "warning"
        title = "Выручка близко к базе, внутри есть сдвиг"
    else:
        tone = "neutral"
        title = "Выручка близко к базе"

    if reasons:
        text = "Главное: " + ", ".join(reasons) + "."
    elif rev_ch >= 8:
        text = "Чеки, состав чека и цена вещи держатся вместе с кассой."
    else:
        text = "Чеки, цена вещи и скидка без резкого сдвига."
    text += " База — те же даты прошлого года."
    return {"tone": tone, "title": title, "text": text}


def build_payload(
    days: list[dict],
    *,
    today: date,
    stock: dict,
    profits: dict,
    weekly: dict | None,
) -> dict:
    segments = abc_segments(days, today)
    first = first_seen(days)
    a_ids = [cid for cid, seg in segments.items() if seg == "A"]
    return {
        "today": today.isoformat(),
        "days": days,
        "segments": segments,
        "a_count": len(a_ids),
        "stock": stock,
        "profits": profits,
        "weekly": weekly or {},
        "abc_now": {
            s: sum(1 for v in segments.values() if v == s) for s in ("A", "B", "C")
        },
    }


def _nice_max(value: float) -> float:
    if value <= 0:
        return 1.0
    import math

    exp = 10 ** math.floor(math.log10(value))
    for step in (1, 2, 2.5, 5, 10):
        candidate = step * exp
        if candidate >= value:
            return float(candidate)
    return float(10 * exp)


def _percentile(values: list[int], q: float) -> float:
    nums = sorted(v for v in values if v > 0)
    if not nums:
        return 1.0
    idx = min(len(nums) - 1, max(0, int(round(q * (len(nums) - 1)))))
    return float(nums[idx])


def _point_revenue(days: list[dict], start: date, end: date, segments: dict[str, str], first: dict[str, str]) -> int:
    return int(aggregate_span(days, start, end, segments, first)["revenue"] or 0)


def _daily_average(values: list[int], labels_today: bool) -> float | None:
    sample = values[:-1] if labels_today and len(values) > 1 else values
    nums = [float(v) for v in sample]
    if not nums:
        return None
    return sum(nums) / len(nums)


def _month_overlays(
    days: list[dict],
    points: list[tuple[str, date, date]],
    today: date,
    segments: dict[str, str],
    first: dict[str, str],
    period: str,
) -> list[dict]:
    if not points:
        return []
    groups: dict[tuple[int, int], list[int]] = {}
    order: list[tuple[int, int]] = []
    for i, (_label, a, b) in enumerate(points):
        key = (a.year, a.month)
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(i)
    overlays = []
    prev_avg = None
    for year, month in order:
        idxs = groups[(year, month)]
        start = date(year, month, 1)
        if month == 12:
            end = date(year, 12, 31)
        else:
            end = date(year, month + 1, 1) - timedelta(days=1)
        end = min(end, today)
        start = max(start, points[idxs[0]][1])
        daily = []
        d = start
        while d <= end:
            daily.append(_point_revenue(days, d, d, segments, first))
            d += timedelta(days=1)
        sample = daily[:-1] if end == today and len(daily) > 1 else daily
        avg = (sum(sample) / len(sample)) if sample else 0
        total = sum(daily)
        if period == "year":
            base_start, base_end = appg_bounds(start, end)
            base_total = _point_revenue(days, base_start, base_end, segments, first)
            value = total
            delta = _change(total, base_total)
        else:
            value = avg
            delta = _change(avg, prev_avg) if prev_avg else None
        overlays.append(
            {
                "from": idxs[0],
                "to": idxs[-1],
                "label": MONTHS_RU[month - 1],
                "value": _r(value),
                "level": _r(avg),
                "delta_pct": delta,
            }
        )
        prev_avg = avg
    return overlays


def _chart(payload: dict, period: str, today: date, segments: dict[str, str], first: dict[str, str]) -> dict:
    if period == "day":
        return {
            "kind": "none",
            "labels": [],
            "sublabels": [],
            "ticks": [],
            "current": [],
            "today_index": None,
            "average": None,
            "overlays": [],
            "y_max": 0,
            "y_ticks": [],
            "show_values": False,
            "clip": False,
            "peaks": [],
            "note": "",
            "caption": "",
            "base_name": "",
        }
    days = payload["days"]
    points = chart_points(period, today)
    labels = []
    sublabels = []
    current = []
    ticks = []
    today_index = None
    for i, (label, a, b) in enumerate(points):
        labels.append(label)
        current.append(_point_revenue(days, a, b, segments, first))
        if a <= today <= b:
            today_index = i
        if period in ("day", "week"):
            sublabels.append(str(a.day))
            ticks.append(True)
        elif period == "month":
            sublabels.append("")
            ticks.append(a.day == 1 or a.day % 5 == 0 or a == today)
        else:
            sublabels.append("")
            ticks.append(bool(label))
    today_in_series = today_index is not None
    kind = "labeled" if period == "week" else ("line" if period == "month" else "overlay")
    overlays = _month_overlays(days, points, today, segments, first, period) if period in ("season", "year") else []
    avg = _daily_average(current, today_in_series) if period == "month" else None
    overlay_levels = [int(ov.get("level") or ov.get("value") or 0) for ov in overlays]
    peak = max([1, *current, int(avg or 0), *overlay_levels])
    typical = max(
        _percentile(current, 0.9),
        float(avg or 0),
        max([float(v) for v in overlay_levels] or [0]),
    )
    clip = period in ("month", "season", "year") and peak > typical * 2.2
    y_max = _nice_max((typical * 1.25) if clip else peak * 1.08)
    y_ticks = [0, y_max * 0.25, y_max * 0.5, y_max * 0.75, y_max]
    note = "Среднее без сегодняшнего дня." if today_in_series and period not in ("day", "week") else ""
    peaks = []
    if clip:
        for i, (_label, a, _b) in enumerate(points):
            if current[i] > y_max:
                peaks.append({"day": a.isoformat(), "value": current[i]})
    if period == "day":
        caption = "Последние 7 дней. Сегодняшний столбец ещё может дополниться."
    elif period == "week":
        caption = "Дни текущей недели, с понедельника."
    elif period == "month":
        caption = "Каждый столбик — день. Пунктир — средняя выручка дня."
    elif period == "season":
        caption = "Линия — выручка дня. Число — средняя выручка дня за месяц, процент — к прошлому месяцу."
    else:
        caption = "Линия — выручка дня. Над чертой — выручка месяца, млн ₽. Под чертой — динамика к тем же датам прошлого года."
    return {
        "kind": kind,
        "labels": labels,
        "sublabels": sublabels,
        "ticks": ticks,
        "current": current,
        "today_index": today_index,
        "average": _r(avg) if avg is not None else None,
        "overlays": overlays,
        "y_max": _r(y_max),
        "y_ticks": [_r(v) for v in y_ticks],
        "show_values": period == "week",
        "clip": clip,
        "peaks": peaks,
        "note": note,
        "caption": caption,
        "base_name": "",
    }


def render_period(payload: dict, period: str, today: date | None = None) -> dict:
    today = today or _d(payload["today"])
    days = payload.get("days") or []
    segments = payload.get("segments") or abc_segments(days, today)
    first = first_seen(days)
    start, end = period_bounds(period, today)
    cur = aggregate_span(days, start, end, segments, first)
    ya, yb = appg_bounds(start, end)
    base = aggregate_span(days, ya, yb, segments, first)
    base_label = "год назад"
    median = None
    revenue_vs_median = None
    if period == "day":
        spans = baseline_spans("day", start, end)
        median = _median_metrics([aggregate_span(days, a, b, segments, first) for a, b in spans])
        revenue_vs_median = _change(cur.get("revenue"), (median or {}).get("revenue"))

    profits = payload.get("profits") or {}
    profit = profits.get(period)
    profit_base = profits.get(f"{period}_base")
    diagnosis = diagnose(cur, base, profit, profit_base, period)
    weekly = payload.get("weekly") or {}
    season_start, season_code = season_bounds(today)

    funnel = [
        {"key": "traffic", "label": "Трафик", "value": None, "base": None, "note": "счётчик ещё не подключён"},
        {"key": "conversion", "label": "Конверсия", "value": None, "base": None, "note": "после счётчика"},
        {"key": "checks", "label": "Чеки", "value": cur.get("checks"), "base": base.get("checks"), "delta_pct": _change(cur.get("checks"), base.get("checks"))},
        {"key": "units_per_check", "label": "Вещей в чеке", "value": cur.get("units_per_check"), "base": base.get("units_per_check"), "delta_pct": _change(cur.get("units_per_check"), base.get("units_per_check"))},
        {"key": "avg_item", "label": "Цена вещи", "value": cur.get("avg_item"), "base": base.get("avg_item"), "delta_pct": _change(cur.get("avg_item"), base.get("avg_item"))},
        {"key": "avg_check", "label": "Средний чек", "value": cur.get("avg_check"), "base": base.get("avg_check"), "delta_pct": _change(cur.get("avg_check"), base.get("avg_check"))},
        {"key": "median_check", "label": "Медианный чек", "value": cur.get("median_check"), "base": base.get("median_check"), "delta_pct": _change(cur.get("median_check"), base.get("median_check"))},
    ]

    watch_ids = set(weekly.get("watch_ids") or [])
    returned = 0
    returned_rev = 0.0
    period_buyers = set()
    for row in _in_span(days, start, end):
        period_buyers.update((row.get("buyers") or {}).keys())
    for cid in period_buyers:
        if cid in watch_ids:
            returned += 1
            returned_rev += sum((row.get("buyers") or {}).get(cid, 0) for row in _in_span(days, start, end))

    return {
        "period": period,
        "from": start.isoformat(),
        "to": end.isoformat(),
        "season_code": season_code,
        "season_from": season_start.isoformat(),
        "base_label": base_label,
        "diagnosis": diagnosis,
        "current": cur,
        "base": base,
        "median": median,
        "revenue_vs_median": revenue_vs_median,
        "delta_pct": _delta_block(cur, base),
        "profit": profit,
        "profit_base": profit_base,
        "funnel": funnel,
        "chart": _chart(payload, period, today, segments, first),
        "clients": {
            "a_count": payload.get("a_count"),
            "abc_counts": payload.get("abc_now"),
            "buyers_a": cur.get("buyers_a"),
            "buyers_new": cur.get("buyers_new"),
            "revenue_a": cur.get("revenue_a"),
            "segments": cur.get("segments"),
            "weekly": {
                "week_start": weekly.get("week_start"),
                "active": weekly.get("active"),
                "watch": weekly.get("watch"),
                "new_active": weekly.get("new_active"),
                "a_status": weekly.get("a_status"),
                "segments": weekly.get("segments"),
                "months_of_stock": weekly.get("months_of_stock"),
            },
            "returned_from_watch": {"clients": returned, "revenue": _r(returned_rev), "watch_size": len(watch_ids)},
        },
        "stock": payload.get("stock") or {},
        "collection": weekly.get("collection"),
        "channels": cur.get("channels"),
        "traffic_ready": False,
    }
