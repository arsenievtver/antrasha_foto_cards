"""Сборка и хранение снимка дашборда магазина."""

from __future__ import annotations

import logging
import threading
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.database import SessionLocal
from app.models.store_dashboard import StoreDashboardSnapshot
from app.models.weekly_insight_report import WeeklyInsightReport
from app.services.a_client_active import load_active_board
from app.services.store_dashboard.compute import build_days, build_payload, render_period
from app.services.store_dashboard.fetch import HTTP_TIMEOUT_SEC, load_raw, profit_window
from app.services.store_dashboard.periods import PERIODS, appg_bounds, history_from, period_bounds
from app.services.warehouse_analytics.constants import STORE_ANTRASHA_ID
from app.services.warehouse_analytics.ms_client import MoySkladAnalyticsClient

log = logging.getLogger("app.store_dashboard.runner")

TZ = ZoneInfo("Europe/Moscow")
STALE_AFTER = timedelta(hours=2)
REFRESH_AFTER = timedelta(minutes=50)

_run_lock = threading.Lock()


class StoreDashboardBusy(RuntimeError):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc)


def latest_done(db: Session) -> StoreDashboardSnapshot | None:
    return db.scalars(
        select(StoreDashboardSnapshot)
        .where(StoreDashboardSnapshot.status == "done")
        .order_by(StoreDashboardSnapshot.finished_at.desc())
        .limit(1)
    ).first()


def latest_any(db: Session) -> StoreDashboardSnapshot | None:
    return db.scalars(select(StoreDashboardSnapshot).order_by(StoreDashboardSnapshot.started_at.desc()).limit(1)).first()


def mark_stale(db: Session) -> None:
    rows = db.scalars(
        select(StoreDashboardSnapshot).where(
            StoreDashboardSnapshot.status == "running",
            StoreDashboardSnapshot.started_at < _now() - STALE_AFTER,
        )
    ).all()
    for row in rows:
        row.status = "error"
        row.error = "Прерван: сервер перезапускался или прогон завис"
        row.finished_at = _now()
    if rows:
        db.commit()


def snapshot_status(db: Session) -> dict[str, Any]:
    mark_stale(db)
    running = db.scalars(
        select(StoreDashboardSnapshot).where(StoreDashboardSnapshot.status == "running").limit(1)
    ).first()
    done = latest_done(db)
    return {
        "running": running is not None,
        "ready": done is not None,
        "generated_at": done.finished_at.isoformat() if done and done.finished_at else None,
        "error": None if done else (latest_any(db).error if latest_any(db) else None),
    }


def create_snapshot(db: Session) -> StoreDashboardSnapshot:
    mark_stale(db)
    if db.scalar(select(StoreDashboardSnapshot.id).where(StoreDashboardSnapshot.status == "running")):
        raise StoreDashboardBusy("Снимок уже собирается")
    row = StoreDashboardSnapshot(status="running")
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _weekly_context(db: Session) -> dict:
    report = db.scalars(
        select(WeeklyInsightReport)
        .where(WeeklyInsightReport.status == "done")
        .order_by(WeeklyInsightReport.week_start.desc(), WeeklyInsightReport.finished_at.desc())
        .limit(1)
    ).first()
    board = load_active_board(db)
    weekly: dict[str, Any] = {}
    if report and report.metrics:
        clients = report.metrics.get("clients") or {}
        season = report.metrics.get("season") or {}
        weekly = {
            "week_start": report.week_start.isoformat(),
            "watch_ids": [w["id"] for w in (report.watchlist or []) if isinstance(w, dict) and w.get("id")],
            "watch": (clients.get("watchlist") or {}).get("clients"),
            "active": (clients.get("active") or {}).get("clients"),
            "a_status": clients.get("a_status"),
            "segments": clients.get("segments"),
            "collection": {
                "code": season.get("code"),
                "on_hand_units": (season.get("collection") or {}).get("on_hand_units"),
                "on_hand_units_ly": (season.get("collection_last_year") or {}).get("on_hand_units"),
                "arrived_units": (season.get("collection") or {}).get("arrived_units"),
                "as_of": (season.get("period") or {}).get("to"),
            },
            "months_of_stock": (report.metrics.get("overall") or {}).get("months_of_stock"),
        }
    if board.get("ready"):
        weekly["new_active"] = (board.get("summary") or {}).get("new")
        weekly["active"] = (board.get("summary") or {}).get("clients") or weekly.get("active")
    return weekly


def _profits(fetcher, today: date) -> dict:
    out = {}
    for period in PERIODS:
        start, end = period_bounds(period, today)
        out[period] = profit_window(fetcher, start, end, store_id=STORE_ANTRASHA_ID)
        a, b = appg_bounds(start, end)
        out[f"{period}_base"] = profit_window(fetcher, a, b, store_id=STORE_ANTRASHA_ID)
    return out


def execute_snapshot(settings: Settings, snapshot_id) -> None:
    if not _run_lock.acquire(blocking=False):
        log.warning("store_dashboard: прогон %s пропущен — уже идёт другой", snapshot_id)
        return
    db = SessionLocal()
    client: MoySkladAnalyticsClient | None = None
    try:
        row = db.get(StoreDashboardSnapshot, snapshot_id)
        if row is None:
            return
        try:
            if not settings.moysklad_configured:
                raise RuntimeError("Не задан MOYSKLAD_TOKEN")
            today = datetime.now(TZ).date()
            client = MoySkladAnalyticsClient(str(settings.moysklad_token).strip(), timeout=HTTP_TIMEOUT_SEC)
            raw, _req = load_raw(client, history_from(today), today)
            fetcher = raw.pop("fetcher")
            days = build_days(raw["sales"], raw["returns"], raw["demands"])
            profits = _profits(fetcher, today)
            payload = build_payload(
                days,
                today=today,
                stock=raw["stock"],
                profits=profits,
                weekly=_weekly_context(db),
            )
            row.payload = payload
            row.ms_requests = fetcher.requests
            row.status = "done"
            log.info("store_dashboard: снимок готов, запросов МойСклад %s", fetcher.requests)
        except Exception as e:  # noqa: BLE001
            log.exception("store_dashboard: снимок упал")
            db.rollback()
            row = db.get(StoreDashboardSnapshot, snapshot_id)
            if row is None:
                return
            row.status = "error"
            row.error = str(e)[:2000]
        row.finished_at = _now()
        db.commit()
    finally:
        if client is not None:
            client.close()
        db.close()
        _run_lock.release()


def needs_refresh(db: Session) -> bool:
    done = latest_done(db)
    if done is None or done.finished_at is None:
        return True
    finished = done.finished_at
    if finished.tzinfo is None:
        finished = finished.replace(tzinfo=timezone.utc)
    return _now() - finished > REFRESH_AFTER


def dashboard_response(db: Session, period: str) -> dict[str, Any]:
    status = snapshot_status(db)
    done = latest_done(db)
    body: dict[str, Any] = {
        "status": "running" if status["running"] else ("ready" if done else "empty"),
        "generated_at": status["generated_at"],
        "error": status["error"],
        "period": period,
    }
    if done and done.payload:
        today = datetime.now(TZ).date()
        body["data"] = render_period(done.payload, period, today)
        body["status"] = "running" if status["running"] else "ready"
    return body


def run_refresh_if_due(settings: Settings) -> None:
    if not settings.moysklad_configured:
        return
    db = SessionLocal()
    try:
        mark_stale(db)
        if db.scalar(select(StoreDashboardSnapshot.id).where(StoreDashboardSnapshot.status == "running")):
            return
        if not needs_refresh(db):
            return
        row = create_snapshot(db)
        snapshot_id = row.id
    except StoreDashboardBusy:
        return
    finally:
        db.close()
    execute_snapshot(settings, snapshot_id)
