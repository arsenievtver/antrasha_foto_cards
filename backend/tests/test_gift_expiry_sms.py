"""Напоминание о сроке сертификата: дата, окно и одно SMS на телефон."""

from __future__ import annotations

import unittest
from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

from app.services.gift_expiry_sms import (
    in_send_window,
    is_due,
    last_valid_day,
    plan_reminders,
    reminder_text,
    run_expiry_sms_if_due,
)

TZ = ZoneInfo("Europe/Moscow")


def _cert(**kwargs):
    base = dict(
        code="AN-1",
        status="ACTIVE",
        indefinite=False,
        created_at=date(2026, 12, 9),
        period=23,
        amount=3000,
        phone="+79000000001",
        expiry_sms_sent_at=None,
    )
    base.update(kwargs)
    return SimpleNamespace(**base)


class GiftExpirySmsTests(unittest.TestCase):
    def test_text_is_one_sms_and_names_last_day(self):
        last = last_valid_day(_cert())
        self.assertEqual(last, date(2026, 12, 31))
        text = reminder_text(last)
        self.assertEqual(text, "31.12 срок действия Вашего сертификата заканчивается. antrasha.ru")
        self.assertLessEqual(len(text), 70)

    def test_due_only_within_week_before_last_day(self):
        cert = _cert()
        self.assertFalse(is_due(cert, date(2026, 12, 23)))
        self.assertTrue(is_due(cert, date(2026, 12, 24)))
        self.assertTrue(is_due(cert, date(2026, 12, 31)))
        self.assertFalse(is_due(cert, date(2027, 1, 1)))

    def test_skips_used_indefinite_and_already_sent(self):
        today = date(2026, 12, 24)
        self.assertFalse(is_due(_cert(status="USED"), today))
        self.assertFalse(is_due(_cert(indefinite=True, period=None), today))
        self.assertFalse(is_due(_cert(amount=0), today))
        self.assertFalse(is_due(_cert(expiry_sms_sent_at=datetime.now(timezone.utc)), today))

    def test_window_is_ten_to_eighteen_moscow(self):
        self.assertFalse(in_send_window(datetime(2026, 12, 24, 9, 59, tzinfo=TZ)))
        self.assertTrue(in_send_window(datetime(2026, 12, 24, 10, 0, tzinfo=TZ)))
        self.assertTrue(in_send_window(datetime(2026, 12, 24, 17, 59, tzinfo=TZ)))
        self.assertFalse(in_send_window(datetime(2026, 12, 24, 18, 0, tzinfo=TZ)))

    def test_one_sms_per_phone_uses_nearest_date(self):
        nearer = _cert(code="AN-1", phone="89000000001", period=23)
        later = _cert(code="AN-2", phone="+79000000001", created_at=date(2026, 12, 11), period=23)
        other = _cert(code="AN-3", phone="+79000000002")
        plans = plan_reminders([later, other, nearer], date(2026, 12, 26))
        self.assertEqual([plan.phone for plan in plans], ["+79000000001", "+79000000002"])
        self.assertEqual(plans[0].text, "31.12 срок действия Вашего сертификата заканчивается. antrasha.ru")
        self.assertEqual({cert.code for cert in plans[0].certificates}, {"AN-1", "AN-2"})

    def test_run_sends_inside_window_and_marks_certificates(self):
        cert = _cert()
        db = _Db([cert])
        settings = SimpleNamespace(gift_expiry_sms_enabled=True, mts_sms_enabled=True)
        with patch("app.services.gift_expiry_sms.send_text_sms", return_value={"sent": True, "sms_id": "sms-1"}):
            result = run_expiry_sms_if_due(
                settings,
                now=datetime(2026, 12, 24, 11, 0, tzinfo=TZ),
                session_factory=lambda: db,
                pause_seconds=0,
            )
        self.assertEqual(result["sent_count"], 1)
        self.assertIsNotNone(cert.expiry_sms_sent_at)
        self.assertEqual(db.commits, 1)

    def test_run_does_not_mark_when_send_fails_or_outside_window(self):
        cert = _cert()
        db = _Db([cert])
        settings = SimpleNamespace(gift_expiry_sms_enabled=True, mts_sms_enabled=True)
        with patch("app.services.gift_expiry_sms.send_text_sms", return_value={"sent": False, "error": "нет сети"}):
            failed = run_expiry_sms_if_due(
                settings,
                now=datetime(2026, 12, 24, 11, 0, tzinfo=TZ),
                session_factory=lambda: db,
                pause_seconds=0,
            )
        self.assertEqual(failed["error_count"], 1)
        self.assertIsNone(cert.expiry_sms_sent_at)
        quiet = run_expiry_sms_if_due(
            settings,
            now=datetime(2026, 12, 24, 21, 0, tzinfo=TZ),
            session_factory=lambda: db,
            pause_seconds=0,
        )
        self.assertIsNone(quiet)


class _Db:
    def __init__(self, certs):
        self.certs = certs
        self.commits = 0
        self.closed = False

    def scalars(self, _stmt):
        return SimpleNamespace(all=lambda: self.certs)

    def commit(self):
        self.commits += 1

    def rollback(self):
        return None

    def close(self):
        self.closed = True


if __name__ == "__main__":
    unittest.main()
