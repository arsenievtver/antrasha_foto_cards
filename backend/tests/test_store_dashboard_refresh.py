"""Обновление дашборда: что пишется в базу, что уходит в МойСклад и когда просыпается планировщик."""

from __future__ import annotations

import threading
import time
import unittest
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

from fastapi import BackgroundTasks
from sqlalchemy import create_engine, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.models.store_dashboard import StoreDashboardSnapshot
from app.routers import admin_store_dashboard as router
from app.services.store_dashboard import runner
from app.services.store_dashboard.compute import build_days, build_payload, profit_totals
from app.services.store_dashboard.hours import live_due
from app.services.store_dashboard.periods import PERIODS
from app.services.warehouse_analytics.ms_client import MoySkladAnalyticsError
from app.services.weekly_insight.fetch import MsFetcher

MSK = ZoneInfo("Europe/Moscow")
TODAY = date(2026, 12, 30)
SETTINGS = SimpleNamespace(moysklad_configured=True, moysklad_token="t", omega_configured=False)


@compiles(JSONB, "sqlite")
def _jsonb(_type, _compiler, **_kw):
    return "JSON"


def _sale(day: str, total: float) -> dict:
    return {
        "id": f"s-{day}-{total}",
        "day": day,
        "agent_id": "a",
        "sum": total,
        "listed": total,
        "units": 1,
        "markdown_units": 0,
    }


def _payload(today: date, revenue: float = 1000) -> dict:
    profits = {
        "day": today.isoformat(),
        "closed": {p: None if p == "day" else profit_totals(5000, 2000) for p in PERIODS},
        "base": {},
        "today": profit_totals(revenue, revenue / 2),
    }
    payload = build_payload(
        build_days([_sale(today.isoformat(), revenue)], [], []),
        today=today,
        stock={},
        profits=profits,
        weekly={},
    )
    return {
        **payload,
        "version": runner.PAYLOAD_VERSION,
        "base_day": today.isoformat(),
        "full_day": today.isoformat(),
        "intakes": {"ready": True, "calc": 2, "brands": [{"brand": "Giovanni"}]},
    }


class RefreshTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        StoreDashboardSnapshot.__table__.create(engine)
        self.Session = sessionmaker(bind=engine, autoflush=False)
        self.addCleanup(engine.dispose)
        self.calls: list[tuple] = []
        self.delay = 0.0
        self.fail: Exception | None = None

        def sales(_f, a, b):
            self.calls.append(("retail", a, b))
            time.sleep(self.delay)
            if self.fail:
                raise self.fail
            return [_sale(b.isoformat(), 7000)]

        def profit(_f, a, b, store_id=None):
            self.calls.append(("profit", a, b))
            return profit_totals(7000, 3000)

        for name, value in {
            "SessionLocal": self.Session,
            "collect_sales": sales,
            "collect_returns": lambda *_a: [],
            "collect_demands": lambda *_a: [],
            "profit_window": profit,
            "_weekly_context": lambda _db: {},
            "_client": lambda *_a, **_k: SimpleNamespace(close=lambda: None),
            "_today": lambda: TODAY,
        }.items():
            patcher = patch.object(runner, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        runner._past_profit.clear()

    def seed(self, status="done", minutes_ago=20, payload=None, error=None):
        at = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
        with self.Session() as db:
            db.add(
                StoreDashboardSnapshot(
                    status=status,
                    payload=payload,
                    error=error,
                    started_at=at,
                    finished_at=None if status == "running" else at,
                )
            )
            db.commit()

    def rows(self, status):
        with self.Session() as db:
            return db.scalars(select(StoreDashboardSnapshot).where(StoreDashboardSnapshot.status == status)).all()

    def board(self):
        with self.Session() as db:
            return runner.board_response(db, SETTINGS)

    def test_live_replaces_only_done_row(self):
        self.seed(payload=_payload(TODAY))
        self.seed("error", error="утренняя сборка не удалась")
        self.seed("running", minutes_ago=0)
        runner.refresh_live(SETTINGS)
        self.assertEqual([len(self.rows(s)) for s in ("done", "error", "running")], [1, 1, 1])
        self.assertEqual(self.board()["periods"]["day"]["current"]["revenue"], 7000)

    def test_failed_live_keeps_numbers_and_time(self):
        self.seed(payload=_payload(TODAY))
        before = self.board()
        self.fail = MoySkladAnalyticsError("Сеть МойСклад: timeout")
        runner.refresh_live(SETTINGS)
        after = self.board()
        self.assertEqual(after["periods"], before["periods"])
        self.assertEqual(after["generated_at"], before["generated_at"])
        self.assertEqual((after["status"], after["error"]), ("ready", "МойСклад не ответил (нет связи)"))
        self.fail = None
        runner.refresh_live(SETTINGS)
        self.assertIsNone(self.board()["error"])

    def test_simultaneous_refreshes_share_one_run(self):
        self.seed(payload=_payload(TODAY))
        self.delay = 0.3
        threads = [threading.Thread(target=runner.refresh_live, args=(SETTINGS,)) for _ in range(3)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len([c for c in self.calls if c[0] == "retail"]), 1)
        self.assertEqual(len(self.rows("done")), 1)

    def test_morning_waits_for_live_and_leaves_no_running_row(self):
        self.seed(payload=_payload(TODAY - timedelta(days=1)))
        self.delay = 0.3
        with patch.object(runner, "build_morning", lambda *_a: _payload(TODAY, 9000)):
            live = threading.Thread(target=runner.refresh_live, args=(SETTINGS,))
            live.start()
            time.sleep(0.1)
            with self.Session() as db:
                snapshot_id = runner.create_snapshot(db).id
            runner.execute_snapshot(SETTINGS, snapshot_id)
            live.join()
        self.assertEqual(self.rows("running"), [])
        self.assertEqual(self.board()["periods"]["day"]["current"]["revenue"], 9000)

    def test_read_starts_nothing_and_stays_on_snapshot_day(self):
        self.seed(payload=_payload(TODAY), minutes_ago=600)
        with patch.object(runner, "_today", lambda: TODAY + timedelta(days=1)), patch.object(
            runner, "_client", side_effect=AssertionError
        ):
            body = self.board()
        self.assertEqual(list(body["periods"]), list(PERIODS))
        self.assertEqual(body["periods"]["day"]["from"], TODAY.isoformat())
        self.assertEqual(body["status"], "ready")
        self.assertEqual((self.calls, self.rows("running")), ([], []))

    def test_past_period_answers_before_profit(self):
        self.seed(payload=_payload(TODAY))
        with self.Session() as db:
            quick = runner.dashboard_response(db, SETTINGS, "month", date(2026, 11, 15), load_profit=False)
            self.assertTrue(quick["profit_pending"])
            self.assertEqual((quick["data"]["from"], quick["data"]["profit"], self.calls), ("2026-11-01", None, []))
            full = runner.dashboard_response(db, SETTINGS, "month", date(2026, 11, 15))
            self.assertFalse(full.get("profit_pending"))
            self.assertEqual(len(self.calls), 2)
            again = runner.dashboard_response(db, SETTINGS, "month", date(2026, 11, 15), load_profit=False)
            self.assertEqual((again["profit_pending"], again["data"], len(self.calls)), (False, full["data"], 2))

    def test_post_returns_same_body_as_get(self):
        self.seed(payload=_payload(TODAY))
        with self.Session() as db, patch.object(router, "settings", SETTINGS):
            posted = router.refresh_dashboard(BackgroundTasks(), db, None)
            self.assertEqual(posted, router.get_dashboard(db, None, None, None, True))
        self.assertEqual(posted["periods"]["day"]["current"]["revenue"], 7000)

    def test_post_without_base_starts_morning_build(self):
        background = BackgroundTasks()
        with self.Session() as db, patch.object(router, "settings", SETTINGS):
            body = router.refresh_dashboard(background, db, None)
            again = router.refresh_dashboard(background, db, None)
        self.assertEqual((body["status"], body["periods"], again["status"]), ("running", None, "running"))
        self.assertEqual(len(background.tasks), 1)

    def test_post_during_morning_build_returns_at_once(self):
        self.seed(payload=_payload(TODAY))
        self.seed("running", minutes_ago=1)
        with self.Session() as db, patch.object(router, "settings", SETTINGS):
            body = router.refresh_dashboard(BackgroundTasks(), db, None)
        self.assertEqual((body["status"], self.calls), ("running", []))
        self.assertIsNotNone(body["periods"])

    def test_post_fills_empty_intakes_in_background(self):
        self.seed(payload={**_payload(TODAY), "intakes": {"brands": []}})
        background = BackgroundTasks()
        with self.Session() as db, patch.object(router, "settings", SETTINGS):
            body = router.refresh_dashboard(background, db, None)
        self.assertEqual((body["status"], self.calls, len(background.tasks)), ("ready", [], 1))
        self.assertIs(background.tasks[0].func, runner.refresh_intakes)

    def test_refresh_intakes_writes_season_brands(self):
        self.seed(payload={**_payload(TODAY), "intakes": {"brands": []}})
        with patch.object(runner, "load_season_intakes", lambda *_a: {"ready": True, "calc": 2, "brands": [{"brand": "OUI"}]}):
            runner.refresh_intakes(SETTINGS)
        self.assertEqual(self.board()["periods"]["season"]["intakes"]["brands"][0]["brand"], "OUI")
        self.assertEqual(len(self.rows("done")), 1)


class ScheduleTests(unittest.TestCase):
    def test_live_hours(self):
        def at(day, hhmm):
            return datetime.fromisoformat(f"2026-12-{day:02d}T{hhmm}:00").replace(tzinfo=MSK)

        for name, last, now, expected in (
            ("до открытия", at(30, "08:05"), at(30, "10:29"), False),
            ("открылись", at(30, "08:05"), at(30, "10:30"), True),
            ("только что обновляли", at(30, "14:00"), at(30, "14:05"), False),
            ("прошло 10 минут", at(30, "14:00"), at(30, "14:10"), True),
            ("чеки после закрытия", at(30, "19:40"), at(30, "19:50"), True),
            ("последнее за день", at(30, "20:10"), at(30, "20:20"), True),
            ("день закрыт", at(30, "20:20"), at(30, "23:50"), False),
            ("после полуночи", at(30, "20:20"), at(31, "00:10"), False),
            ("суббота до 11:00", at(26, "08:05"), at(26, "10:45"), False),
            ("суббота открылась", at(26, "08:05"), at(26, "11:00"), True),
            ("суббота закрыта", at(26, "18:50"), at(26, "19:10"), False),
        ):
            with self.subTest(name):
                self.assertEqual(live_due(last, now), expected)

    def test_next_job(self):
        def at(hhmm, day=30):
            return datetime.fromisoformat(f"2026-12-{day}T{hhmm}:00").replace(tzinfo=MSK)

        today, yesterday = _payload(TODAY), _payload(TODAY - timedelta(days=1))
        for name, payload, done_at, failed_at, now, expected in (
            ("базы нет", None, None, None, at("03:00"), "morning"),
            ("старая версия", {**today, "version": 0}, at("09:00"), None, at("12:00"), "morning"),
            ("нет поставок", {k: v for k, v in today.items() if k != "intakes"}, at("12:00"), None, at("12:10"), "intakes"),
            ("пустые поставки", {**today, "intakes": {"ready": False, "brands": []}}, at("12:00"), None, at("12:10"), "intakes"),
            ("заглушка без флага", {**today, "intakes": {"brands": []}}, at("12:00"), None, at("12:10"), "intakes"),
            ("ночь", yesterday, at("20:20", 29), None, at("07:55"), None),
            ("утро", yesterday, at("20:20", 29), None, at("08:00"), "morning"),
            ("утро упало, бутик открыт", yesterday, at("20:20", 29), at("10:20"), at("10:35"), "live"),
            ("утро упало час назад", yesterday, at("10:35"), at("09:30"), at("10:40"), "morning"),
            ("день", today, at("12:00"), None, at("12:10"), "live"),
            ("вечер", today, at("20:20"), None, at("21:00"), None),
        ):
            with self.subTest(name):
                self.assertEqual(runner.next_job(payload, done_at, failed_at, now), expected)


class FetcherRetryTests(unittest.TestCase):
    def attempts(self, status, **kw):
        client = SimpleNamespace(get=lambda *_a, **_k: (_ for _ in ()).throw(MoySkladAnalyticsError("x", status=status)))
        fetcher = MsFetcher(client, **kw)
        with patch("app.services.weekly_insight.fetch.time.sleep") as sleep, self.assertRaises(MoySkladAnalyticsError):
            fetcher._get("/x", {})
        return fetcher.requests, sum(c.args[0] for c in sleep.call_args_list)

    def test_weekly_report_retries_are_unchanged(self):
        self.assertEqual(self.attempts(None), (4, 60.0))
        self.assertEqual(self.attempts(429), (7, 63.0))

    def test_quick_retries(self):
        quick = {"rate_retries": 2, "network_retries": 1, "network_pause": 2.0}
        self.assertEqual(self.attempts(None, **quick), (2, 2.0))
        self.assertEqual(self.attempts(429, **quick), (3, 9.0))
