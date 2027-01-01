"""Правила кассы: ULID↔UUID, раскладка скидки и предпочтительное списание."""

from __future__ import annotations

import unittest
from datetime import date

from app.services.gift_certificates import new_ulid
from app.services.moysklad_loyalty_rules import (
    LoyaltyApiError,
    allocate_largest_remainder,
    certificate_expire_utc,
    parse_preferred_spend,
    recalc_positions,
    receipt_total_kopecks,
    returned_total_kopecks,
    ulid_to_uuid,
    uuid_to_ulid,
)


def _position(price, quantity, product_id="prod-1"):
    return {
        "assortment": {"meta": {"id": product_id, "href": f"/product/{product_id}"}},
        "quantity": quantity,
        "price": price,
        "pack": {"id": "pack-1", "name": "шт", "quantity": 1},
        "idType": "native",
    }


class UlidUuidTests(unittest.TestCase):
    def test_roundtrip(self):
        ulid = new_ulid()
        converted = ulid_to_uuid(ulid)
        self.assertEqual(uuid_to_ulid(converted), ulid)
        self.assertEqual(len(converted), 36)


class PreferredSpendTests(unittest.TestCase):
    def test_floor_and_empty(self):
        self.assertIsNone(parse_preferred_spend(None))
        self.assertEqual(parse_preferred_spend(10.9), 10)

    def test_negative_rejected(self):
        with self.assertRaises(LoyaltyApiError) as ctx:
            parse_preferred_spend(-1)
        self.assertEqual(ctx.exception.status_code, 412)


class RecalcPositionsTests(unittest.TestCase):
    def test_three_items_discount_and_bonus(self):
        positions, quote = recalc_positions(
            [_position(1000, 3)],
            known_customer=True,
            discount_percent=10,
            balance=5000,
            transaction_type="SPENDING",
            preferred_spend=1000,
            excluded_ids=set(),
        )
        self.assertEqual(quote["spend"], 1000)
        self.assertEqual(quote["to_pay_kopecks"], 170000)
        prices = sorted(
            (row["quantity"], row["discountedPrice"]) for row in positions
        )
        self.assertEqual(prices, [(1, 566.66), (2, 566.67)])
        self.assertEqual(receipt_total_kopecks(positions), 170000)
        self.assertIn("pack", positions[0])
        self.assertEqual(positions[0]["idType"], "native")

    def test_unknown_customer_keeps_original_price(self):
        positions, quote = recalc_positions(
            [_position(1000, 1)],
            known_customer=False,
            discount_percent=10,
            balance=5000,
            transaction_type="SPENDING",
            preferred_spend=None,
            excluded_ids=set(),
        )
        self.assertEqual(quote["spend"], 0)
        self.assertEqual(positions[0]["discountedPrice"], 1000)
        self.assertEqual(positions[0]["discountPercent"], 0)

    def test_excluded_stays_at_original_price(self):
        positions, quote = recalc_positions(
            [_position(1000, 1, "keep"), _position(500, 1, "skip")],
            known_customer=True,
            discount_percent=10,
            balance=0,
            transaction_type="EARNING",
            preferred_spend=None,
            excluded_ids={"skip"},
        )
        by_id = {row["assortment"]["meta"]["id"]: row for row in positions}
        self.assertEqual(by_id["skip"]["discountedPrice"], 500)
        self.assertEqual(by_id["keep"]["discountedPrice"], 900)
        self.assertEqual(quote["spend"], 0)
        self.assertEqual(
            receipt_total_kopecks(positions),
            quote["to_pay_kopecks"] + quote["excluded_kopecks"],
        )

    def test_largest_remainder_prefers_fractional(self):
        allocated = allocate_largest_remainder(10, [1, 1], fractional_first=[False, True])
        self.assertEqual(sum(allocated), 10)
        self.assertEqual(allocated[1], 5)

    def test_expire_date_is_moscow_midnight_in_utc(self):
        self.assertEqual(certificate_expire_utc(date(2027, 1, 31)), "2027-01-31 21:00:00")

    def test_return_skips_excluded_and_reads_card_kopecks(self):
        total = returned_total_kopecks(
            {
                "positions": [
                    {"assortment": {"meta": {"id": "keep"}}, "quantity": 1, "discountedPrice": 90},
                    {"assortment": {"meta": {"id": "skip"}}, "quantity": 1, "discountedPrice": 50},
                ]
            },
            {"skip"},
        )
        self.assertEqual(total, 9000)
        empty = returned_total_kopecks({"cashSum": 10, "noCashSum": 2500, "positions": []})
        self.assertEqual(empty, 3500)
        only_excluded = returned_total_kopecks(
            {
                "positions": [
                    {"assortment": {"meta": {"id": "skip"}}, "quantity": 1, "discountedPrice": 50}
                ],
                "cashSum": 50,
                "noCashSum": 0,
            },
            {"skip"},
        )
        self.assertEqual(only_excluded, 0)


if __name__ == "__main__":
    unittest.main()
