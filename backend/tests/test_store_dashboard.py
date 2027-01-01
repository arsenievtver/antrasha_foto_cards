"""Дашборд магазина: периоды, воронка и диагноз на синтетике."""

from __future__ import annotations

import unittest
from datetime import date

from unittest.mock import patch

from app.services.store_dashboard import runner
from app.services.store_dashboard.compute import (
    aggregate_span,
    build_days,
    build_payload,
    current_profit,
    diagnose,
    profit_totals,
    render_period,
    replace_days,
)
from app.services.store_dashboard.fetch import _sale_doc
from app.services.store_dashboard.periods import appg_bounds, chart_points, history_from, is_past, period_bounds
from app.services.store_dashboard.traffic import parse_hours, parse_profile, parse_traffic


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

    def test_month_chart_has_days(self):
        pts = chart_points("month", *period_bounds("month", date(2026, 12, 3)))
        self.assertEqual([p[0] for p in pts], ["1", "2", "3"])

    def test_week_chart_is_days_from_monday(self):
        pts = chart_points("week", *period_bounds("week", date(2026, 12, 25)))
        self.assertEqual([p[0] for p in pts], ["пн", "вт", "ср", "чт", "пт"])
        self.assertEqual(pts[0][1], date(2026, 12, 21))

    def test_season_chart_is_daily(self):
        pts = chart_points("season", *period_bounds("season", date(2026, 12, 25)))
        self.assertEqual(pts[0][1], date(2026, 8, 1))
        self.assertEqual(pts[-1][1], date(2026, 12, 25))
        self.assertGreater(len(pts), 100)

    def test_year_chart_is_daily(self):
        pts = chart_points("year", *period_bounds("year", date(2026, 12, 25)))
        self.assertEqual(pts[0][1], date(2026, 1, 1))
        self.assertEqual(len(pts), 359)

    def test_past_periods_are_whole(self):
        today = date(2026, 12, 28)
        self.assertEqual(period_bounds("week", today, date(2025, 11, 27)), (date(2025, 11, 24), date(2025, 11, 30)))
        self.assertEqual(period_bounds("month", today, date(2025, 2, 10)), (date(2025, 2, 1), date(2025, 2, 28)))
        self.assertEqual(period_bounds("day", today, date(2027, 1, 5)), (today, today))
        self.assertEqual(period_bounds("year", today, date(2025, 1, 1)), (date(2025, 1, 1), date(2025, 12, 31)))
        self.assertEqual(period_bounds("season", today, date(2026, 3, 10)), (date(2026, 2, 1), date(2026, 7, 31)))
        self.assertEqual(period_bounds("season", today, date(2026, 1, 10)), (date(2025, 8, 1), date(2026, 1, 31)))
        self.assertEqual(period_bounds("season", today, date(2026, 12, 1)), (date(2026, 8, 1), today))
        self.assertTrue(is_past("month", today, date(2026, 11, 1)))
        self.assertFalse(is_past("month", today, date(2026, 12, 3)))
        self.assertTrue(is_past("season", today, date(2026, 3, 1)))
        self.assertFalse(is_past("season", today, date(2026, 8, 1)))
        self.assertTrue(is_past("year", today, date(2025, 6, 1)))
        self.assertFalse(is_past("year", today, date(2026, 1, 1)))

    def test_full_month_compares_with_full_month(self):
        self.assertEqual(appg_bounds(date(2025, 2, 1), date(2025, 2, 28)), (date(2024, 2, 1), date(2024, 2, 29)))

    def test_history_covers_three_years(self):
        self.assertEqual(history_from(date(2026, 12, 28)), date(2023, 1, 1))


class ComputeTests(unittest.TestCase):
    def test_returns_reduce_revenue(self):
        days = build_days(
            [_sale("2026-12-24", "c1", 10000, units=1)],
            [{"id": "r1", "day": "2026-12-24", "sum": 2000, "units": 1}],
            [_sale("2026-12-24", "d1", 5000, agent="company")],
        )
        cur = aggregate_span(days, date(2026, 12, 24), date(2026, 12, 24), {"a1": "A", "company": "A"}, {"a1": "2026-12-24"})
        self.assertEqual(cur["revenue"], 13000)
        self.assertEqual(cur["checks"], 2)
        self.assertEqual(cur["demand_revenue"], 5000)
        self.assertEqual(cur["channels"]["boutique"], 8000)
        self.assertEqual(cur["channels"]["demand"], 5000)
        self.assertEqual(cur["buyers_a"], 2)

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
        self.assertFalse(day["compare"])
        self.assertIsNone(day["base"])
        self.assertIsNone(day["diagnosis"])
        self.assertEqual(current_profit({"today": profit_totals(100, 40)}, "day"), (None, None))
        self.assertEqual(
            current_profit({"closed": {"day": None}, "today": profit_totals(100, 40)}, "day")[0]["revenue"],
            100,
        )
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

    def test_traffic_skips_missing_days(self):
        body = [{"statistics": [
            {"date": "2026-12-24", "pc": {"input": -1}},
            {"date": "2026-12-25", "pc": {"input": 7}},
            {"date": "2026-12-26", "pc": {"input": 0}},
        ]}]
        self.assertEqual(parse_traffic(body), {"2026-12-25": 7, "2026-12-26": 0})

    def test_profile_and_hours(self):
        body = [{"statistics": [
            {"date": "2026-12-27", "ai": {"menPercent": 62, "womenPercent": 38, "menAndWomenAverageStayTime": 1260}},
            {"date": "2026-12-28", "ai": {"menPercent": -1, "womenPercent": -1, "menAndWomenAverageStayTime": -1}},
        ]}]
        self.assertEqual(parse_profile(body), {"2026-12-27": {"men": 62.0, "women": 38.0, "stay": 1260.0}})
        hours = parse_hours([{"statistics": [
            {"date": "2026-12-27 11:00", "pc": {"input": 5}},
            {"date": "2026-12-27 12:00", "pc": {"input": -1}},
        ]}])
        self.assertEqual(hours["2026-12-27"][11], 5)
        self.assertEqual(hours["2026-12-27"][12], 0)

    def test_day_chart_and_visitor_revenue(self):
        sale = _sale("2026-12-27", "c", 12000)
        sale["retail"] = True
        sale["hour"] = 13
        days = build_days([sale], [], [])
        traffic = {"2026-12-27": 4}
        payload = build_payload(
            days,
            today=date(2026, 12, 27),
            stock={},
            profits={},
            weekly={},
            traffic=traffic,
            counter={"2026-12-27": {"men": 50, "women": 50, "stay": 1200}},
            traffic_hours={"2026-12-27": [0] * 11 + [2, 0, 2] + [0] * 10},
        )
        view = render_period(payload, "day", date(2026, 12, 27))
        rows = {r["key"]: r for r in view["funnel"]}
        block = view["traffic_block"]
        self.assertEqual(view["chart"]["kind"], "none")
        self.assertNotIn("men", rows)
        self.assertEqual(block["men"], 50)
        self.assertEqual(block["stay"], 20)
        self.assertEqual(block["per_visitor"], 3000)
        self.assertEqual(block["chart"]["kind"], "traffic")
        self.assertEqual(block["chart"]["current"], [0, 2, 0, 2, 0])

    def test_conversion_uses_only_counted_days(self):
        sales = [_sale(f"2026-12-{d:02d}", f"c{d}", 20000) for d in range(1, 21)]
        days = build_days(sales, [], [])
        traffic = {f"2026-12-{d:02d}": 10 for d in range(11, 21)}
        payload = build_payload(days, today=date(2026, 12, 20), stock={}, profits={}, weekly={}, traffic=traffic)
        view = render_period(payload, "month", date(2026, 12, 20))
        rows = {r["key"]: r for r in view["funnel"]}
        self.assertTrue(view["traffic_ready"])
        self.assertEqual(rows["traffic"]["value"], 100)
        self.assertEqual(rows["traffic"]["hint"], "с 11 дек")
        self.assertIsNone(rows["traffic"]["base"])
        self.assertEqual(rows["conversion"]["value"], 10.0)
        self.assertEqual(view["chart"]["traffic"][9], None)
        self.assertEqual(view["chart"]["traffic"][10], 10)
        self.assertEqual(len(view["chart"]["traffic"]), 20)
        day = {r["key"]: r for r in render_period(payload, "day", date(2026, 12, 20))["funnel"]}
        self.assertIsNone(day["traffic"]["hint"])
        season = render_period(payload, "season", date(2026, 12, 20))
        traffic_chart = season["traffic_block"]["chart"]
        self.assertEqual(len(traffic_chart["current"]), len(season["chart"]["current"]))
        self.assertIsNone(traffic_chart["current"][0])
        self.assertEqual(traffic_chart["current"][-1], 10)

    def test_traffic_compares_with_last_year(self):
        days = build_days([_sale("2025-12-01", "y", 10000), _sale("2026-12-01", "c", 10000)], [], [])
        traffic = {"2025-12-01": 20, "2026-12-01": 10}
        payload = build_payload(days, today=date(2026, 12, 1), stock={}, profits={}, weekly={}, traffic=traffic)
        rows = {r["key"]: r for r in render_period(payload, "month", date(2026, 12, 1))["funnel"]}
        self.assertEqual(rows["traffic"]["base"], 20)
        self.assertEqual(rows["traffic"]["delta_pct"], -50.0)
        self.assertEqual(rows["conversion"]["base"], 5.0)

    def test_past_month_view(self):
        sales = [_sale("2024-11-10", "y", 10000), _sale("2025-11-10", "c", 30000), _sale("2026-12-01", "n", 5000)]
        payload = build_payload(build_days(sales, [], []), today=date(2026, 12, 28), stock={}, profits={}, weekly={})
        view = render_period(payload, "month", date(2026, 12, 28), date(2025, 11, 5))
        self.assertTrue(view["past"])
        self.assertEqual(view["current"]["revenue"], 30000)
        self.assertEqual(view["base"]["revenue"], 10000)
        self.assertEqual(len(view["chart"]["current"]), 30)
        self.assertIsNone(view["chart"]["today_index"])
        self.assertEqual(view["chart"]["average"], 1000)
        oldest = render_period(payload, "month", date(2026, 12, 28), date(2023, 5, 1))
        self.assertFalse(oldest["compare"])

    def test_replace_days(self):
        days = build_days([_sale("2026-12-27", "a", 100), _sale("2026-12-28", "b", 200)], [], [])
        fresh = build_days([_sale("2026-12-28", "c", 300)], [], [])
        merged = replace_days(days, fresh, date(2026, 12, 28))
        self.assertEqual([r["sales"] for r in merged], [100, 300])

    def test_profit_adds_today_to_closed_part(self):
        profits = {"closed": {"month": profit_totals(1000, 500)}, "base": {}, "today": profit_totals(1000, 0)}
        payload = build_payload([], today=date(2026, 12, 28), stock={}, profits=profits, weekly={})
        self.assertEqual(render_period(payload, "month", date(2026, 12, 28))["profit"]["margin_pct"], 75.0)


def _pos(name: str, price_kop: float, qty: float = 1, discount: float = 0, path: str = "") -> dict:
    return {
        "quantity": qty,
        "price": price_kop,
        "discount": discount,
        "assortment": {"name": name, "pathName": path},
    }


class CertificateSaleTests(unittest.TestCase):
    def test_certificate_check_counts_in_revenue_and_stays_out_of_goods(self):
        goods = _sale_doc(
            {
                "id": "g",
                "moment": "2026-12-30 11:10:00",
                "agent": {"id": "a1", "name": "Клиент"},
                "_positions": [_pos("шарф", 1_350_000, path="Женское")],
            }
        )
        cert = _sale_doc(
            {
                "id": "c",
                "moment": "2026-12-30 15:46:00",
                "agent": {"id": "a2", "name": "Клиент"},
                "_positions": [_pos("сертификат 5000", 500_000, path="Сертификат")],
            }
        )
        self.assertEqual(cert["sum"], 5000)
        self.assertEqual(cert["goods_sum"], 0)
        self.assertEqual(cert["units"], 0)
        days = build_days([goods, cert], [], [])
        span = aggregate_span(days, date(2026, 12, 30), date(2026, 12, 30), {}, {})
        self.assertEqual(span["revenue"], 18500)
        self.assertEqual(span["checks"], 2)
        self.assertEqual(span["units_per_check"], 1)
        self.assertEqual(span["avg_item"], 13500)
        self.assertEqual(span["avg_check"], 9250)
        self.assertEqual(days[0]["buyers"]["a2"], 5000)

    def test_mixed_check_adds_certificate_money_and_only_goods_units(self):
        sale = _sale_doc(
            {
                "id": "m",
                "moment": "2026-12-30 12:00:00",
                "_positions": [
                    _pos("жакет", 1_000_000, path="Женское"),
                    _pos("C4E-20-сертификат", 500_000, path="Сертификаты"),
                ],
            }
        )
        self.assertEqual(sale["sum"], 15000)
        self.assertEqual(sale["goods_sum"], 10000)
        self.assertEqual(sale["units"], 1)
        days = build_days([sale], [], [])
        span = aggregate_span(days, date(2026, 12, 30), date(2026, 12, 30), {}, {})
        self.assertEqual(span["units_per_check"], 1)
        self.assertEqual(span["avg_item"], 10000)
        self.assertEqual(span["avg_check"], 15000)

    def test_certificate_return_reduces_revenue(self):
        days = build_days(
            [],
            [{"day": "2026-12-30", "sum": 5000, "goods_sum": 0, "units": 0}],
            [],
        )
        span = aggregate_span(days, date(2026, 12, 30), date(2026, 12, 30), {}, {})
        self.assertEqual(span["revenue"], -5000)
        self.assertEqual(span["units"], 0)


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.calls = []

        def retail(_f, a, b):
            self.calls.append(("retail", a, b))
            return [_sale(b.isoformat(), "x", 1000)], []

        def sales(_f, a, b):
            self.calls.append(("retail", a, b))
            return [_sale(b.isoformat(), "x", 1000)]

        def demands(_f, a, b):
            self.calls.append(("demand", a, b))
            return []

        def profit(_f, a, b, store_id=None):
            self.calls.append(("profit", a, b))
            return profit_totals(100, 50)

        for name, fn in {
            "collect_retail": retail,
            "collect_sales": sales,
            "collect_returns": lambda *_a: [],
            "collect_demands": demands,
            "oldest_edited_demand": lambda *_a: None,
            "profit_window": profit,
            "load_stock": lambda *_a: {},
            "load_season_intakes": lambda *_a: {"ready": True, "calc": 2, "brands": [{"brand": "Giovanni"}], "shipments": 1},
            "_weekly_context": lambda _db: {},
            "_counter": lambda *_a, **_k: {"traffic": None, "counter": None, "hours": None},
            "_client": lambda *_a, **_k: type("C", (), {"close": lambda self: None})(),
        }.items():
            patcher = patch.object(runner, name, fn)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_morning_then_live(self):
        today = date(2026, 12, 28)
        first = runner.build_morning(None, None, None, today, None)
        self.assertEqual(self.calls[0], ("retail", date(2023, 1, 1), today))

        self.calls.clear()
        live, _requests = runner.build_live(None, today, first, {})
        self.assertCountEqual(self.calls, [("retail", today, today), ("demand", today, today), ("profit", today, today)])
        self.assertEqual(len(live["days"]), 1)
        self.assertEqual(first["intakes"]["shipments"], 1)
        self.assertEqual(live["intakes"]["brands"][0]["brand"], "Giovanni")
        bare = {k: v for k, v in first.items() if k != "intakes"}
        kept, _ = runner.build_live(None, today, bare, {})
        self.assertNotIn("intakes", kept)

        self.calls.clear()
        tomorrow = date(2026, 12, 29)
        nxt = runner.build_morning(None, None, None, tomorrow, live)
        self.assertEqual(self.calls[0], ("retail", date(2026, 11, 29), tomorrow))
        self.assertEqual(nxt["full_day"], today.isoformat())
        self.assertEqual([r["day"] for r in nxt["days"]], ["2026-12-29"])

    def test_morning_reloads_from_edited_demand(self):
        first = runner.build_morning(None, None, None, date(2026, 12, 28), None)
        self.calls.clear()
        with patch.object(runner, "oldest_edited_demand", lambda *_a: date(2026, 10, 1)):
            runner.build_morning(None, None, None, date(2026, 12, 29), first)
        self.assertEqual(self.calls[0], ("retail", date(2026, 10, 1), date(2026, 12, 29)))

    def test_live_catches_up_missed_days(self):
        first = runner.build_morning(None, None, None, date(2026, 12, 26), None)
        self.calls.clear()
        live, _requests = runner.build_live(None, date(2026, 12, 28), first, {})
        self.assertIn(("retail", date(2026, 12, 26), date(2026, 12, 28)), self.calls)
        self.assertEqual([c for c in self.calls if c[0] == "profit"], [("profit", date(2026, 12, 28), date(2026, 12, 28))])
        self.assertEqual(live["profits"]["day"], "2026-12-28")
        self.assertEqual(live["base_day"], "2026-12-26")
