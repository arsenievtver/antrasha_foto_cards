"""Продажи поставок сезона: остаток карточек, списания и порядок FIFO."""

from __future__ import annotations

import unittest
from datetime import date

from app.services.store_dashboard.compute import build_days, build_payload, render_period
from app.services.store_dashboard.intakes import display_brand, find_recards, render_intakes, sell_through


def _doc(doc_id: str, name: str, day: str, brand: str, lines: list[tuple[str, float]], **extra) -> dict:
    return {
        "id": doc_id,
        "name": name,
        "day": day,
        "moment": extra.get("moment") or f"{day} 12:00:00",
        "brand": brand,
        "store": extra.get("store") or "s1",
        "description": extra.get("description") or "",
        "lines": [
            {"key": key, "qty": qty, "cost": 1000, "name": extra.get("line_name") or key}
            for key, qty in lines
        ],
    }


class IntakeSellThroughTests(unittest.TestCase):
    def test_display_keeps_gender_apart(self):
        self.assertEqual(display_brand("DUNO(жен)"), "DUNO жен")
        self.assertEqual(display_brand("Giovanni"), "Giovanni")
        self.assertEqual(display_brand(""), "Без марки")

    def test_giovanni_like_intake(self):
        intakes = [_doc("g1", "00041", "2026-09-09", "Giovanni", [("a", 2), ("b", 42)])]
        stock = {"b": {"qty": 31, "cost": 9000}}
        block = sell_through(intakes, stock, {"a": 1}, date(2027, 1, 1))
        brand = block["brands"][0]
        self.assertEqual(block["arrived"], 44)
        self.assertEqual(block["sold"], 12)
        self.assertEqual(block["written_off"], 1)
        self.assertEqual(block["left"], 31)
        self.assertEqual(block["days"], 114)
        self.assertEqual(brand["sold_pct"], 27.3)
        self.assertTrue(brand["slow"])
        self.assertEqual(brand["shipments"][0]["name"], "00041")

    def test_fifo_keeps_stock_on_newer_intake(self):
        intakes = [
            _doc("old", "00040", "2026-09-07", "OUI", [("x", 4)]),
            _doc("new", "00050", "2026-10-26", "OUI", [("x", 4)]),
        ]
        block = sell_through(intakes, {"x": {"qty": 3, "cost": 1000}}, {}, date(2026, 12, 1))
        ships = {s["name"]: s for s in block["brands"][0]["shipments"]}
        self.assertEqual(ships["00040"]["sold"], 4)
        self.assertEqual(ships["00040"]["left"], 0)
        self.assertEqual(ships["00050"]["sold"], 1)
        self.assertEqual(ships["00050"]["left"], 3)
        self.assertEqual(block["brands"][0]["sold"], 5)
        self.assertEqual(block["brands"][0]["left"], 3)

    def test_render_recounts_days_and_hides_on_past_period(self):
        intakes = [_doc("g1", "00041", "2026-09-09", "Giovanni", [("a", 10)])]
        block = sell_through(intakes, {"a": {"qty": 10, "cost": 1000}}, {}, date(2026, 12, 1))
        aged = render_intakes(block, date(2026, 12, 10))
        self.assertEqual(aged["days"], 92)
        self.assertEqual(aged["brands"][0]["shipments"][0]["days"], 92)

        payload = build_payload(build_days([], [], []), today=date(2026, 12, 28), stock={}, profits={}, weekly={})
        payload["intakes"] = block
        current = render_period(payload, "season", date(2026, 12, 28))
        day = render_period(payload, "day", date(2026, 12, 28))
        past = render_period(payload, "month", date(2026, 12, 28), date(2026, 11, 5))
        self.assertEqual(current["intakes"]["brands"][0]["brand"], "Giovanni")
        self.assertIsNone(day["intakes"])
        self.assertIsNone(past["intakes"])

    def test_opening_stock_counts_in_sold(self):
        intakes = [_doc("g1", "00041", "2026-09-09", "Giovanni", [("a", 10)])]
        block = sell_through(intakes, {"a": {"qty": 12, "cost": 1000}}, {}, date(2026, 12, 1), {"a": {"qty": 5, "cost": 1000}})
        brand = block["brands"][0]
        self.assertEqual((block["arrived"], block["opening"], block["available"], block["sold"], block["left"]), (10, 5, 15, 3, 12))
        self.assertEqual(brand["sold_pct"], 20.0)

    def test_recard_keeps_sales_of_replaced_cards(self):
        first = _doc(
            "e1",
            "00037",
            "2026-08-24",
            "Антраша",
            [("old-w", 126), ("old-b", 125)],
            moment="2026-08-24 14:50:00",
        )
        first["lines"][0]["name"] = 'Футболка свободная "Антраша" (белый)'
        first["lines"][1]["name"] = 'Футболка свободная "Антраша" (черный)'
        recard = _doc(
            "e2",
            "00054",
            "2026-11-05",
            "Антраша",
            [("new-w", 183), ("new-b", 167)],
            moment="2026-11-05 12:57:00",
            description="Импорт начальных остатков",
        )
        recard["lines"][0]["name"] = 'Футболка свободная "Антраша" 06112026/08.26 (белый, ОЗ2027, 48)'
        recard["lines"][1]["name"] = 'Футболка свободная "Антраша" 05112026/08.26 (черный, ОЗ2027, 48)'
        loss = {
            "id": "l1",
            "name": "00013",
            "day": "2026-11-05",
            "moment": "2026-11-05 12:31:00",
            "store": "s1",
            "lines": [
                {"key": "old-w", "qty": 187, "name": 'Футболка свободная "Антраша" (белый)'},
                {"key": "old-b", "qty": 167, "name": 'Футболка свободная "Антраша" (черный)'},
            ],
        }
        recards = find_recards([first, recard], [loss])
        self.assertEqual(len(recards), 1)
        stock = {"new-w": {"qty": 174, "cost": 1415}, "new-b": {"qty": 161, "cost": 1415}}
        opening = {"old-w": {"qty": 76, "cost": 1415}, "old-b": {"qty": 52, "cost": 1415}}
        block = sell_through([first, recard], stock, {}, date(2027, 1, 1), opening, recards)
        brand = block["brands"][0]
        self.assertEqual(block["shipments"], 1)
        self.assertEqual(brand["shipments"][0]["name"], "00037")
        self.assertEqual((brand["arrived"], brand["opening"], brand["available"], brand["sold"], brand["left"], brand["written_off"]), (251, 128, 379, 40, 335, 4))
