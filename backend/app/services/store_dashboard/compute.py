"""Сборка дневных рядов и ответа дашборда по выбранному периоду."""

from __future__ import annotations

import statistics
from collections import defaultdict
from datetime import date, timedelta
from typing import Iterable

from app.services.store_dashboard.periods import (
    MONTHS_RU,
    appg_bounds,
    chart_points,
    history_from,
    is_past,
    period_bounds,
)
from app.services.store_dashboard.intakes import render_intakes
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
                "goods_sales": 0.0,
                "returns": 0.0,
                "goods_returns": 0.0,
                "checks": 0,
                "goods_checks": 0,
                "units": 0.0,
                "return_units": 0.0,
                "listed": 0.0,
                "markdown_units": 0.0,
                "check_sums": [],
                "buyers": {},
                "demand_sum": 0.0,
                "demand_count": 0,
                "check_hours": [0] * 24,
            },
        )

    for s in [*sales, *demands]:
        r = row(s["day"])
        r["sales"] += s["sum"]
        r["goods_sales"] += s["goods_sum"] if "goods_sum" in s else s["sum"]
        r["checks"] += 1
        if (s.get("units") or 0) > 0:
            r["goods_checks"] += 1
        r["units"] += s["units"]
        r["listed"] += s["listed"]
        r["markdown_units"] += s["markdown_units"]
        r["check_sums"].append(s["sum"])
        if s.get("agent_id"):
            r["buyers"][s["agent_id"]] = r["buyers"].get(s["agent_id"], 0) + s["sum"]
        hour = s.get("hour")
        if s.get("retail") and isinstance(hour, int) and 0 <= hour <= 23:
            r["check_hours"][hour] += 1
    for ret in returns:
        r = row(ret["day"])
        r["returns"] += ret["sum"]
        r["goods_returns"] += ret["goods_sum"] if "goods_sum" in ret else ret["sum"]
        r["return_units"] += ret["units"]
    for dmd in demands:
        r = row(dmd["day"])
        r["demand_sum"] += dmd["sum"]
        r["demand_count"] += 1

    out = []
    for day in sorted(days):
        r = days[day]
        r["sales"] = round(r["sales"], 2)
        r["goods_sales"] = round(r["goods_sales"], 2)
        r["returns"] = round(r["returns"], 2)
        r["goods_returns"] = round(r["goods_returns"], 2)
        r["listed"] = round(r["listed"], 2)
        r["demand_sum"] = round(r["demand_sum"], 2)
        r["units"] = round(r["units"], 2)
        r["return_units"] = round(r["return_units"], 2)
        r["markdown_units"] = round(r["markdown_units"], 2)
        out.append(r)
    return out


def replace_days(days: list[dict], fresh: list[dict], start: date) -> list[dict]:
    """Заменяет все дни начиная с start свежими строками."""
    lo = start.isoformat()
    return [r for r in days if r["day"] < lo] + [r for r in fresh if r["day"] >= lo]


def profit_totals(revenue: float, cogs: float) -> dict:
    profit = revenue - cogs
    return {
        "revenue": round(revenue, 2),
        "cogs": round(cogs, 2),
        "profit": round(profit, 2),
        "margin_pct": round(profit / revenue * 100, 1) if revenue else None,
        "markup_pct": round(profit / cogs * 100, 1) if cogs else None,
    }


def merge_profit(*parts: dict | None) -> dict | None:
    items = [p for p in parts if p]
    if not items:
        return None
    return profit_totals(sum(p.get("revenue") or 0 for p in items), sum(p.get("cogs") or 0 for p in items))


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
    goods_sales = sum(r["goods_sales"] if "goods_sales" in r else r["sales"] for r in rows)
    goods_returns = sum(r["goods_returns"] if "goods_returns" in r else r["returns"] for r in rows)
    goods_checks = sum(r["goods_checks"] if "goods_checks" in r else r["checks"] for r in rows)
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
        "units_per_check": round(units / goods_checks, 2) if goods_checks else None,
        "avg_item": _r((goods_sales - goods_returns) / units) if units else None,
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
            "boutique": _r(revenue - demand_sum),
            "demand": _r(demand_sum),
            "outlet": 0,
        },
    }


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
    traffic: dict[str, int] | None = None,
    counter: dict[str, dict] | None = None,
    traffic_hours: dict[str, list[int]] | None = None,
) -> dict:
    segments = abc_segments(days, today)
    a_ids = [cid for cid, seg in segments.items() if seg == "A"]
    return {
        "today": today.isoformat(),
        "history_from": history_from(today).isoformat(),
        "days": days,
        "segments": segments,
        "a_count": len(a_ids),
        "stock": stock,
        "profits": profits,
        "weekly": weekly or {},
        "traffic": traffic,
        "counter": counter,
        "traffic_hours": traffic_hours,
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


def _revenue_index(days: list[dict]) -> dict[str, int]:
    return {r["day"]: int(round(r["sales"] - r["returns"])) for r in days}


def _daily_average(values: list[int], labels_today: bool) -> float | None:
    sample = values[:-1] if labels_today and len(values) > 1 else values
    nums = [float(v) for v in sample]
    if not nums:
        return None
    return sum(nums) / len(nums)


def _month_overlays(
    revenue: dict[str, int],
    points: list[tuple[str, date, date]],
    today: date,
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
            daily.append(revenue.get(d.isoformat(), 0))
            d += timedelta(days=1)
        sample = daily[:-1] if end == today and len(daily) > 1 else daily
        avg = (sum(sample) / len(sample)) if sample else 0
        total = sum(daily)
        if period == "year":
            base_start, base_end = appg_bounds(start, end)
            lo, hi = base_start.isoformat(), base_end.isoformat()
            base_total = sum(v for k, v in revenue.items() if lo <= k <= hi)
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


def _empty_chart() -> dict:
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


def _line_chart(labels: list[str], current: list, ticks: list[bool], sublabels: list[str], caption: str) -> dict:
    nums = [v for v in current if v is not None]
    if not labels or not nums or not any(nums):
        return _empty_chart()
    peak = max(nums)
    y_max = _nice_max(peak * 1.15)
    return {
        "kind": "traffic",
        "labels": labels,
        "days": [],
        "sublabels": sublabels,
        "ticks": ticks,
        "current": current,
        "today_index": None,
        "average": None,
        "overlays": [],
        "y_max": _r(y_max),
        "y_ticks": [_r(y_max * q) for q in (0, 0.5, 1)],
        "show_values": False,
        "clip": False,
        "peaks": [],
        "note": "",
        "caption": caption,
        "base_name": "",
    }


def _traffic_series(traffic: dict[str, int] | None, points: list[tuple[str, date, date]]) -> list:
    if not traffic:
        return []
    return [traffic.get(a.isoformat()) for _label, a, _b in points]


def _rolling_traffic(traffic: dict[str, int], days: list[date], window: int = 7) -> list:
    """Среднее по дням со счётчиком. День без счётчика остаётся пустым."""
    out = []
    for i, day in enumerate(days):
        if day.isoformat() not in traffic:
            out.append(None)
            continue
        vals = []
        for prev in days[max(0, i - window + 1) : i + 1]:
            key = prev.isoformat()
            if key in traffic:
                vals.append(traffic[key])
        out.append(round(sum(vals) / len(vals), 1) if vals else None)
    return out


def _traffic_chart(payload: dict, period: str, start: date, end: date) -> dict:
    """Линия трафика: по часам за день, по дням за неделю и месяц, среднее за 7 дней за сезон и год."""
    if period == "day":
        visitors = (payload.get("traffic_hours") or {}).get(start.isoformat())
        if not visitors or not any(visitors):
            return _empty_chart()
        active = [i for i, v in enumerate(visitors) if v]
        lo = max(0, active[0] - 1)
        hi = min(23, active[-1] + 1)
        hours = list(range(lo, hi + 1))
        return _line_chart(
            [str(h) for h in hours],
            [visitors[i] for i in hours],
            [h % 2 == 0 or h == hours[0] or h == hours[-1] for h in hours],
            [""] * len(hours),
            "Линия — вошедшие по часам.",
        )
    traffic = payload.get("traffic") or {}
    points = chart_points(period, start, end)
    if period in ("season", "year"):
        days = [a for _label, a, _b in points]
        labels = [label for label, _a, _b in points]
        ticks = [bool(label) for label in labels]
        current = _rolling_traffic(traffic, days)
        return _line_chart(labels, current, ticks, [""] * len(labels), "Линия — среднее число вошедших за 7 дней.")
    raw = [(label, a, traffic.get(a.isoformat())) for label, a, _b in points]
    while raw and raw[0][2] is None:
        raw.pop(0)
    while raw and raw[-1][2] is None:
        raw.pop()
    short = len(raw) <= 14
    labels = []
    sublabels = []
    ticks = []
    current = []
    for i, (label, a, value) in enumerate(raw):
        current.append(value)
        if period == "week" or short:
            labels.append(str(a.day) if short and period != "week" else label)
            sublabels.append("" if short and period != "week" else str(a.day))
            ticks.append(True)
        else:
            labels.append(str(a.day))
            sublabels.append("")
            ticks.append(a.day == 1 or a.day % 5 == 0 or i == 0 or i == len(raw) - 1)
    return _line_chart(labels, current, ticks, sublabels, "Линия — вошедшие за день.")


def _traffic_block(payload: dict, period: str, days: list[dict], start: date, end: date, compare: bool) -> dict | None:
    traffic = payload.get("traffic")
    if not traffic:
        return None
    span = _traffic_span(traffic, days, start, end)
    if span is None:
        return {"ready": False}
    profile = _profile_span(payload.get("counter") or {}, traffic, start, end)
    visitors = span["visitors"]
    per = _r(_covered_boutique(days, traffic, start, end) / visitors) if visitors else None
    first = _d(min(traffic))
    partial = first > start
    hint = f"с {first.day} {MONTHS_RU[first.month - 1]}" if partial else None
    ya, yb = appg_bounds(start, end)
    base_ok = compare and first <= ya and not partial
    base_profile = _profile_span(payload.get("counter") or {}, traffic, ya, yb) if base_ok else {}
    base_span = _traffic_span(traffic, days, ya, yb) if base_ok else None
    base_per = None
    if base_span and base_span["visitors"]:
        base_per = _r(_covered_boutique(days, traffic, ya, yb) / base_span["visitors"])
    return {
        "ready": True,
        "hint": hint,
        "visitors": visitors,
        "visitors_base": (base_span or {}).get("visitors"),
        "visitors_delta": _change(visitors, (base_span or {}).get("visitors")),
        "men": profile["men"],
        "women": profile["women"],
        "men_base": base_profile.get("men"),
        "women_base": base_profile.get("women"),
        "stay": profile["stay"],
        "stay_base": base_profile.get("stay"),
        "stay_delta": _change(profile["stay"], base_profile.get("stay")),
        "per_visitor": per,
        "per_visitor_base": base_per,
        "per_visitor_delta": _change(per, base_per),
        "chart": _traffic_chart(payload, period, start, end),
    }


def _chart(payload: dict, period: str, today: date, start: date, end: date) -> dict:
    if period == "day":
        return _empty_chart()
    revenue = _revenue_index(payload["days"])
    points = chart_points(period, start, end)
    labels = []
    sublabels = []
    current = []
    ticks = []
    today_index = None
    for i, (label, a, b) in enumerate(points):
        labels.append(label)
        current.append(revenue.get(a.isoformat(), 0))
        if a <= today <= b:
            today_index = i
        if period == "week":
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
    overlays = _month_overlays(revenue, points, today, period) if period in ("season", "year") else []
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
    visitors = _traffic_series(payload.get("traffic"), points) if period in ("week", "month") else []
    traffic_peak = max([v for v in visitors if v is not None] or [0])
    traffic_max = _nice_max(traffic_peak * 1.15) if traffic_peak else 0
    if period == "week":
        caption = "Дни недели, с понедельника. Нажмите на день, чтобы открыть его."
    elif period == "month":
        caption = "Каждый столбик — день. Пунктир — средняя выручка дня. Нажмите на день, чтобы открыть его."
    elif period == "season":
        caption = "Линия — выручка дня. Число — средняя выручка дня за месяц, процент — к прошлому месяцу."
    else:
        caption = "Линия — выручка дня. Над чертой — выручка месяца, млн ₽. Под чертой — динамика к тем же датам прошлого года."
    if traffic_max:
        caption = f"{caption} Линия — трафик."
    return {
        "kind": kind,
        "labels": labels,
        "days": [a.isoformat() for _label, a, _b in points],
        "sublabels": sublabels,
        "ticks": ticks,
        "current": current,
        "today_index": today_index,
        "average": _r(avg) if avg is not None else None,
        "overlays": overlays,
        "y_max": _r(y_max),
        "y_ticks": [_r(v) for v in y_ticks],
        "traffic": visitors if traffic_max else [],
        "traffic_y_max": _r(traffic_max),
        "traffic_y_ticks": [_r(traffic_max * q) for q in (0, 0.5, 1)] if traffic_max else [],
        "show_values": period == "week",
        "clip": clip,
        "peaks": peaks,
        "note": note,
        "caption": caption,
        "base_name": "",
    }


def _traffic_span(traffic: dict[str, int], days: list[dict], start: date, end: date) -> dict | None:
    """Входы и конверсия только по дням, за которые есть данные счётчика."""
    lo, hi = start.isoformat(), end.isoformat()
    covered = {d: v for d, v in traffic.items() if lo <= d <= hi}
    if not covered:
        return None
    visitors = sum(covered.values())
    checks = sum(r["checks"] for r in days if r["day"][:10] in covered)
    return {"visitors": visitors, "conversion": _pct(checks, visitors)}


def _traffic_rows(
    traffic: dict[str, int] | None, days: list[dict], start: date, end: date, compare: bool = True
) -> list[dict]:
    if traffic is None:
        return [
            {"key": "traffic", "label": "Трафик", "value": None, "base": None, "note": "счётчик ещё не подключён"},
            {"key": "conversion", "label": "Конверсия", "value": None, "base": None, "note": "после счётчика"},
        ]
    cur = _traffic_span(traffic, days, start, end)
    if cur is None:
        return [
            {"key": "traffic", "label": "Трафик", "value": None, "base": None, "note": "нет данных счётчика"},
            {"key": "conversion", "label": "Конверсия", "value": None, "base": None},
        ]
    first = _d(min(traffic))
    partial = first > start
    ya, yb = appg_bounds(start, end)
    base = _traffic_span(traffic, days, ya, yb) if compare and first <= ya and not partial else None
    base = base or {}
    hint = f"с {first.day} {MONTHS_RU[first.month - 1]}" if partial else None
    return [
        {
            "key": "traffic",
            "label": "Трафик",
            "value": cur["visitors"],
            "base": base.get("visitors"),
            "delta_pct": _change(cur["visitors"], base.get("visitors")),
            "hint": hint,
        },
        {
            "key": "conversion",
            "label": "Конверсия",
            "value": cur["conversion"],
            "base": base.get("conversion"),
            "delta_pct": _change(cur["conversion"], base.get("conversion")),
            "hint": hint,
        },
    ]


def _profile_span(counter: dict[str, dict], traffic: dict[str, int], start: date, end: date) -> dict:
    lo, hi = start.isoformat(), end.isoformat()
    men_w = women_w = stay_w = 0.0
    gender_n = stay_n = 0
    for day, visitors in traffic.items():
        if not (lo <= day <= hi) or visitors <= 0:
            continue
        row = counter.get(day) or {}
        if "men" in row and "women" in row:
            men_w += row["men"] * visitors
            women_w += row["women"] * visitors
            gender_n += visitors
        if "stay" in row:
            stay_w += row["stay"] * visitors
            stay_n += visitors
    return {
        "men": round(men_w / gender_n, 1) if gender_n else None,
        "women": round(women_w / gender_n, 1) if gender_n else None,
        "stay": round(stay_w / stay_n / 60) if stay_n else None,
    }


def _covered_boutique(days: list[dict], traffic: dict[str, int], start: date, end: date) -> float:
    lo, hi = start.isoformat(), end.isoformat()
    covered = {d for d in traffic if lo <= d <= hi}
    total = 0.0
    for row in days:
        if row["day"] in covered:
            total += row["sales"] - row["returns"] - row["demand_sum"]
    return total


def current_profit(profits: dict, period: str) -> tuple[dict | None, dict | None]:
    closed = profits.get("closed") or {}
    if period not in closed:
        return None, None  # утренняя база на этот день ещё не собрана
    return merge_profit(closed[period], profits.get("today")), (profits.get("base") or {}).get(period)


def render_period(
    payload: dict,
    period: str,
    today: date | None = None,
    on: date | None = None,
    past_profit: tuple[dict | None, dict | None] = (None, None),
) -> dict:
    today = today or _d(payload["today"])
    days = payload.get("days") or []
    first = first_seen(days)
    start, end = period_bounds(period, today, on)
    past = is_past(period, today, on)
    floor = _d(payload.get("history_from") or history_from(today).isoformat())
    segments = abc_segments(days, end) if past else (payload.get("segments") or abc_segments(days, today))
    cur = aggregate_span(days, start, end, segments, first)
    ya, yb = appg_bounds(start, end)
    compare = period != "day" and ya >= floor
    base = aggregate_span(days, ya, yb, segments, first) if compare else {}

    profit, profit_base = past_profit if past else current_profit(payload.get("profits") or {}, period)
    if not compare:
        profit_base = None
    diagnosis = diagnose(cur, base, profit, profit_base, period) if compare else None
    weekly = payload.get("weekly") or {}
    season_start, season_code = season_bounds(end)

    def row(key: str, label: str) -> dict:
        return {
            "key": key,
            "label": label,
            "value": cur.get(key),
            "base": base.get(key),
            "delta_pct": _change(cur.get(key), base.get(key)),
        }

    traffic = payload.get("traffic")
    funnel = [
        *_traffic_rows(traffic, days, start, end, compare),
        row("checks", "Чеки"),
        row("units_per_check", "Вещей в чеке"),
        row("avg_item", "Цена вещи"),
        row("avg_check", "Средний чек"),
        row("median_check", "Медианный чек"),
    ]

    watch_ids = set(weekly.get("watch_ids") or [])
    returned = 0
    returned_rev = 0.0
    period_rows = _in_span(days, start, end)
    period_buyers = set()
    for r in period_rows:
        period_buyers.update((r.get("buyers") or {}).keys())
    for cid in period_buyers & watch_ids:
        returned += 1
        returned_rev += sum((r.get("buyers") or {}).get(cid, 0) for r in period_rows)

    return {
        "period": period,
        "from": start.isoformat(),
        "to": end.isoformat(),
        "today": today.isoformat(),
        "history_from": floor.isoformat(),
        "past": past,
        "compare": compare,
        "season_code": season_code,
        "season_from": season_start.isoformat(),
        "base_label": "год назад" if compare else "",
        "diagnosis": diagnosis,
        "current": cur,
        "base": base or None,
        "delta_pct": _delta_block(cur, base),
        "profit": profit,
        "profit_base": profit_base,
        "funnel": funnel,
        "chart": _chart(payload, period, today, start, end),
        "traffic_block": _traffic_block(payload, period, days, start, end, compare),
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
        "intakes": None if past or period != "season" else render_intakes(payload.get("intakes"), today),
        "channels": cur.get("channels"),
        "boutique_delta_pct": _change(cur["channels"]["boutique"], (base.get("channels") or {}).get("boutique")),
        "traffic_ready": traffic is not None,
    }
