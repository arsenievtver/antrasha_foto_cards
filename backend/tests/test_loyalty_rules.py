"""Правила кошелька: срок, статус, FIFO и формула чека."""

from __future__ import annotations

import unittest
from datetime import date, datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from app.services.loyalty_rules import (
    STATUS_ACTIVE,
    STATUS_CANCELLED,
    STATUS_EXPIRED,
    STATUS_USED,
    active_balance,
    grant_expires_on,
    grant_status,
    moscow_today,
    plan_fifo,
    quote_check,
)

MSK = ZoneInfo("Europe/Moscow")


def _grant(**kwargs):
    data = {
        "id": "01AAAAAAAAAAAAAAAAAAAAAAAA",
        "remaining": 1000,
        "issued_on": date(2027, 1, 1),
        "expires_on": date(2027, 4, 1),
        "cancelled_at": None,
    }
    data.update(kwargs)
    return SimpleNamespace(**data)


class LoyaltyTermTests(unittest.TestCase):
    def test_default_three_months_inclusive(self):
        self.assertEqual(grant_expires_on(date(2027, 1, 1), 3), date(2027, 4, 1))

    def test_month_end_clamps(self):
        self.assertEqual(grant_expires_on(date(2027, 1, 31), 1), date(2027, 2, 28))

    def test_moscow_today_uses_moscow_date(self):
        moment = datetime(2027, 1, 1, 0, 30, tzinfo=MSK)
        self.assertEqual(moscow_today(moment), date(2027, 1, 1))


class LoyaltyStatusTests(unittest.TestCase):
    def test_status_order(self):
        today = date(2027, 4, 2)
        self.assertEqual(
            grant_status(_grant(cancelled_at=datetime(2027, 1, 2), remaining=0), today),
            STATUS_CANCELLED,
        )
        self.assertEqual(grant_status(_grant(remaining=0), today), STATUS_USED)
        self.assertEqual(grant_status(_grant(expires_on=date(2027, 4, 1)), today), STATUS_EXPIRED)
        self.assertEqual(
            grant_status(_grant(expires_on=date(2027, 4, 2), remaining=10), date(2027, 4, 2)),
            STATUS_ACTIVE,
        )

    def test_balance_sums_only_active(self):
        today = date(2027, 3, 1)
        grants = [
            _grant(id="a", remaining=1000),
            _grant(id="b", remaining=500, expires_on=date(2027, 2, 1)),
            _grant(id="c", remaining=200, cancelled_at=datetime(2027, 1, 5)),
            _grant(id="d", remaining=0),
        ]
        self.assertEqual(active_balance(grants, today), 1000)


class LoyaltyFifoTests(unittest.TestCase):
    def test_fifo_orders_by_expiry_then_issued_then_id(self):
        today = date(2027, 2, 1)
        grants = [
            _grant(id="c", remaining=300, expires_on=date(2027, 5, 1), issued_on=date(2027, 1, 1)),
            _grant(id="a", remaining=200, expires_on=date(2027, 4, 1), issued_on=date(2027, 1, 10)),
            _grant(id="b", remaining=400, expires_on=date(2027, 4, 1), issued_on=date(2027, 1, 1)),
        ]
        self.assertEqual(plan_fifo(grants, 500, today), [("b", 400), ("a", 100)])


class LoyaltyQuoteTests(unittest.TestCase):
    def test_examples_40000(self):
        cases = (
            (5, 38000, 19000, 19000, 19000),
            (10, 36000, 18000, 18000, 18000),
            (15, 34000, 17000, 17000, 17000),
        )
        for discount, after, cap, spend, pay in cases:
            quote = quote_check(40000, discount_percent=discount, balance=20000)
            self.assertEqual(quote.after_kopecks, after * 100)
            self.assertEqual(quote.cap_rubles, cap)
            self.assertEqual(quote.spend, spend)
            self.assertEqual(quote.to_pay_kopecks, pay * 100)
            self.assertGreaterEqual(quote.to_pay_kopecks * 2, quote.after_kopecks)

    def test_kopecks_12990_at_15(self):
        quote = quote_check(12990, discount_percent=15, balance=20000)
        self.assertEqual(quote.as_dict()["after"], 11041.50)
        self.assertEqual(quote.cap_rubles, 5520)
        self.assertEqual(quote.spend, 5520)
        self.assertGreaterEqual(quote.to_pay_kopecks * 2, quote.after_kopecks)

    def test_requested_cannot_exceed_cap_or_balance(self):
        quote = quote_check(40000, discount_percent=5, balance=5000, bonus_requested=19000)
        self.assertEqual(quote.spend, 5000)
        quote = quote_check(40000, discount_percent=5, balance=20000, bonus_requested=1000)
        self.assertEqual(quote.spend, 1000)
        self.assertEqual(quote.to_pay_kopecks, 37000 * 100)

    def test_rejects_other_discounts(self):
        with self.assertRaises(ValueError):
            quote_check(1000, discount_percent=7, balance=0)
        with self.assertRaises(ValueError):
            quote_check(1000, discount_percent=20, balance=0)

    def test_no_discount_still_caps_half(self):
        quote = quote_check(10000, discount_percent=None, balance=9000)
        self.assertEqual(quote.cap_rubles, 5000)
        self.assertEqual(quote.spend, 5000)
        self.assertEqual(quote.to_pay_kopecks, 5000 * 100)


if __name__ == "__main__":
    unittest.main()
