"""Дашборд магазина: периоды, воронка и диагноз на синтетике."""

from __future__ import annotations

import unittest
from datetime import date

from app.services.store_dashboard.compute import aggregate_span, build_days, diagnose, render_period, build_payload
from app.services.store_dashboard.periods import baseline_spans, chart_points, period_bounds


def _sale(day: str, check: str, total: float, agent: str | None = "a1", units: float = 1, discount: float = 10) -> dict:
    return {
        "id": check,
        "day": day,
        "agent_id": agent,
        "sum": total,
        "listed": total / (1 - discount / 100) if discount < 100 else total,
        "units": units,
        "markdown_units": units if discount > 20 else 0,
    }


class PeriodTests(unittest.TestCase):
    def test_week_starts_monday(self):
        start, end = period_bounds("week", date(2026, 12, 25))
        self.assertEqual(start, date(2026, 12, 21))
        self.assertEqual(end, date(2026, 12, 25))

    def test_season_from_august(self):
        start, end = period_bounds("season", date(2026, 12, 25))
        self.assertEqual(start, date(2026, 8, 1))
        self.assertEqual(end, date(2026, 12, 25))

    def test_day_baseline_is_eight_weeks(self):
        spans = baseline_spans("day", date(2026, 12, 25), date(2026, 12, 25))
        self.assertEqual(len(spans), 8)
        self.assertEqual(spans[0][0], date(2026, 12, 18))

    def test_month_chart_has_days(self):
        pts = chart_points("month", date(2026, 12, 3))
        self.assertEqual([p[0] for p in pts], ["1", "2", "3"])

    def test_week_chart_is_days_from_monday(self):
        pts = chart_points("week", date(2026, 12, 25))
        self.assertEqual([p[0] for p in pts], ["пн", "вт", "ср", "чт", "пт"])
        self.assertEqual(pts[0][1], date(2026, 12, 21))

    def test_season_chart_is_daily(self):
        pts = chart_points("season", date(2026, 12, 25))
        self.assertEqual(pts[0][1], date(2026, 8, 1))
        self.assertEqual(pts[-1][1], date(2026, 12, 25))
        self.assertGreater(len(pts), 100)

    def test_year_chart_is_daily(self):
        pts = chart_points("year", date(2026, 12, 25))
        self.assertEqual(pts[0][1], date(2026, 1, 1))
        self.assertEqual(len(pts), 359)


class ComputeTests(unittest.TestCase):
    def test_returns_reduce_revenue(self):
        days = build_days(
            [_sale("2026-12-24", "c1", 10000, units=1)],
            [{"id": "r1", "day": "2026-12-24", "sum": 2000, "units": 1}],
            [{"id": "d1", "day": "2026-12-24", "sum": 5000}],
        )
        cur = aggregate_span(days, date(2026, 12, 24), date(2026, 12, 24), {"a1": "A"}, {"a1": "2026-12-24"})
        self.assertEqual(cur["revenue"], 8000)
        self.assertEqual(cur["checks"], 1)
        self.assertEqual(cur["demand_revenue"], 5000)
        self.assertEqual(cur["buyers_a"], 1)

    def test_diagnosis_flags_check_drop(self):
        cur = {"revenue": 80000, "checks": 4, "avg_item": 15000, "units_per_check": 2, "markdown_units_pct": 20, "buyers_a": 2}
        base = {"revenue": 120000, "checks": 8, "avg_item": 15000, "units_per_check": 2, "markdown_units_pct": 18, "buyers_a": 3}
        d = diagnose(cur, base, {"margin_pct": 55}, {"margin_pct": 56}, "week")
        self.assertEqual(d["tone"], "danger")
        self.assertIn("меньше чеков", d["text"])
        self.assertIn("прошлого года", d["text"])

    def test_render_period_has_funnel(self):
        sales = [_sale(f"2026-12-{d:02d}", f"c{d}", 20000, agent="a1") for d in range(1, 21)]
        days = build_days(sales, [], [])
        payload = build_payload(days, today=date(2026, 12, 20), stock={}, profits={}, weekly={})
        view = render_period(payload, "month", date(2026, 12, 20))
        self.assertEqual(view["current"]["checks"], 20)
        self.assertTrue(any(x["key"] == "avg_item" for x in view["funnel"]))
        self.assertEqual(view["chart"]["kind"], "line")
        self.assertEqual(len(view["chart"]["current"]), 20)
        self.assertEqual(view["base_label"], "год назад")
        week = render_period(payload, "week", date(2026, 12, 20))
        self.assertEqual(week["chart"]["kind"], "labeled")
        self.assertTrue(week["chart"]["show_values"])
        self.assertEqual(week["base_label"], "год назад")
        day = render_period(payload, "day", date(2026, 12, 20))
        self.assertEqual(day["chart"]["kind"], "none")
        self.assertIsNotNone(day["median"])
        season = render_period(payload, "season", date(2026, 12, 20))
        self.assertEqual(season["chart"]["kind"], "overlay")
        self.assertTrue(season["chart"]["overlays"])
        self.assertIsNone(season["chart"]["average"])
        self.assertIn("прошлому месяцу", season["chart"]["caption"])

    def test_spike_does_not_flatten_month_scale(self):
        sales = [_sale(f"2026-12-{d:02d}", f"c{d}", 20000, agent="a1") for d in range(1, 19)]
        sales.append(_sale("2026-12-19", "c19", 800000, agent="a1"))
        days = build_days(sales, [], [])
        payload = build_payload(days, today=date(2026, 12, 20), stock={}, profits={}, weekly={})
        chart = render_period(payload, "month", date(2026, 12, 20))["chart"]
        self.assertTrue(chart["clip"])
        self.assertLess(chart["y_max"], 800000)
        self.assertEqual(max(chart["current"]), 800000)
        self.assertEqual(chart["peaks"][0]["day"], "2026-12-19")

    def test_year_overlay_is_month_total_vs_appg(self):
        sales = []
        for d in range(1, 11):
            sales.append(_sale(f"2025-01-{d:02d}", f"y{d}", 10000, agent="a1"))
            sales.append(_sale(f"2026-01-{d:02d}", f"c{d}", 20000, agent="a1"))
        days = build_days(sales, [], [])
        payload = build_payload(days, today=date(2026, 1, 10), stock={}, profits={}, weekly={})
        chart = render_period(payload, "year", date(2026, 1, 10))["chart"]
        jan = chart["overlays"][0]
        self.assertEqual(jan["value"], 200000)
        self.assertEqual(jan["level"], 20000)
        self.assertEqual(jan["delta_pct"], 100.0)
        self.assertLess(chart["y_max"], 200000)
        self.assertIn("прошлого года", chart["caption"])
