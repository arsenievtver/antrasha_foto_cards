"""Текст уведомления «Спрос» в MAX и то, что оно уходит тем же каналом, что примерки."""

from __future__ import annotations

import unittest
import uuid
from datetime import datetime, timezone
from unittest.mock import patch

from app.services.max_notify import (
    _MaxHttpResult,
    format_staff_feedback_text,
    send_staff_feedback_notification,
)


class StaffFeedbackMaxTests(unittest.TestCase):
    def test_message_has_author_and_text(self):
        text = format_staff_feedback_text(
            author_label="Аня",
            text="Спрашивали мужские джинсы Acne 34/32 — нет размера",
            created_at=datetime(2026, 12, 9, 8, 45, tzinfo=timezone.utc),
        )
        self.assertTrue(text.startswith("Спрос\n"))
        self.assertIn("Аня", text)
        self.assertIn("09.12.2026 11:45", text)
        self.assertIn("Спрашивали мужские джинсы Acne 34/32 — нет размера", text)

    def test_send_uses_existing_max_delivery(self):
        sent = _MaxHttpResult(status_code=200, body="ok")
        with (
            patch("app.services.max_notify.max_notify_configured", return_value=True),
            patch("app.services.max_notify.settings") as settings,
            patch("app.services.max_notify._max_post_messages_via_curl", return_value=sent) as curl,
        ):
            settings.max_bot_token = "token"
            settings.max_notify_user_id = 42
            settings.max_relay_secret = ""
            settings.max_relay_unix = ""
            settings.max_notify_relay_url = ""
            send_staff_feedback_notification(
                feedback_id=uuid.uuid4(),
                author_label="Аня",
                text="Нет пальто Max Mara 42",
                created_at=datetime(2026, 12, 9, 8, 45, tzinfo=timezone.utc),
            )
        body = curl.call_args.kwargs["json_body"]
        self.assertEqual(body["notify"], True)
        self.assertIn("Аня", body["text"])
        self.assertIn("Нет пальто Max Mara 42", body["text"])
        self.assertEqual(curl.call_args.kwargs["user_id"], 42)
