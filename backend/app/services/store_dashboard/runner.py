"""Сборка и хранение снимка дашборда магазина.

Утром обновляется база по вчерашний день, днём перезапрашивается только сегодняшний день.
"""

from __future__ import annotations

import logging
import threading
from collections import OrderedDict
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.database import SessionLocal
from app.models.store_dashboard import StoreDashboardSnapshot
from app.models.weekly_insight_report import WeeklyInsightReport
from app.services.a_client_active import load_active_board
from app.services.store_dashboard.compute import (
    build_days,
    build_payload,
    render_period,
    replace_days,
)
from app.services.store_dashboard.fetch import (
    collect_demands,
    collect_retail,
    load_stock,
    oldest_edited_demand,
    profit_window,
)
from app.services.store_dashboard.periods import PERIODS, appg_bounds, history_from, is_past, period_bounds
from app.services.store_dashboard.traffic import load_hours, load_profile, load_traffic
from app.services.warehouse_analytics.constants import STORE_ANTRASHA_ID
from app.services.warehouse_analytics.ms_client import MoySkladAnalyticsClient
from app.services.weekly_insight.fetch import HTTP_TIMEOUT_SEC, MsFetcher

log = logging.getLogger("app.store_dashboard.runner")

TZ = ZoneInfo("Europe/Moscow")
STALE_AFTER = timedelta(hours=2)
LIVE_AFTER = timedelta(minutes=15)
LIVE_COOLDOWN = timedelta(seconds=30)
RETRY_AFTER = timedelta(hours=1)
MORNING_HOUR = 8
RECHECK_DAYS = 30
FULL_EVERY_DAYS = 7
PAST_PROFIT_CACHE = 200
PAYLOAD_VERSION = 4

_run_lock = threading.Lock()
_past_profit: OrderedDict[tuple[date, date], dict] = OrderedDict()
_past_lock = threading.Lock()


class StoreDashboardBusy(RuntimeError):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _today() -> date:
    return datetime.now(TZ).date()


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


def reset_interrupted(db: Session) -> None:
    """При старте API незавершённые прогоны прошлого процесса уже не продолжатся."""
    db.execute(delete(StoreDashboardSnapshot).where(StoreDashboardSnapshot.status == "running"))
    db.commit()


def _running(db: Session) -> bool:
    return db.scalar(select(StoreDashboardSnapshot.id).where(StoreDashboardSnapshot.status == "running").limit(1)) is not None


def snapshot_status(db: Session) -> dict[str, Any]:
    mark_stale(db)
    done = latest_done(db)
    last = latest_any(db)
    return {
        "running": _running(db),
        "ready": done is not None,
        "generated_at": done.finished_at.isoformat() if done and done.finished_at else None,
        "error": last.error if last and last.status == "error" else None,
    }


def create_snapshot(db: Session) -> StoreDashboardSnapshot:
    mark_stale(db)
    if _running(db):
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


def _client(settings: Settings, timeout: float = HTTP_TIMEOUT_SEC) -> MoySkladAnalyticsClient:
    return MoySkladAnalyticsClient(str(settings.moysklad_token).strip(), timeout=timeout)


def _profit(fetcher: MsFetcher, start: date, end: date) -> dict:
    return profit_window(fetcher, start, end, store_id=STORE_ANTRASHA_ID)


def _profits(fetcher: MsFetcher, today: date, previous: dict | None = None) -> dict:
    """Закрытая часть периодов по вчера и отдельно сегодняшний день."""
    if previous and previous.get("day") == today.isoformat():
        return {**previous, "today": _profit(fetcher, today, today)}
    yesterday = today - timedelta(days=1)
    closed: dict[str, dict | None] = {}
    base: dict[str, dict] = {}
    for period in PERIODS:
        start, end = period_bounds(period, today)
        closed[period] = _profit(fetcher, start, yesterday) if start <= yesterday else None
        if period != "day":
            base[period] = _profit(fetcher, *appg_bounds(start, end))
    return {"day": today.isoformat(), "closed": closed, "base": base, "today": _profit(fetcher, today, today)}


def _merge_days(previous: dict | None, fresh: dict, start: date) -> dict:
    lo = start.isoformat()
    return {**{d: v for d, v in (previous or {}).items() if d < lo}, **fresh}


def _counter(settings: Settings, start: date, today: date, previous: dict | None) -> dict:
    """Дневной трафик, пол, время в бутике и почасовые входы."""
    empty = {"traffic": None, "counter": None, "hours": None}
    if not settings.omega_configured:
        return empty
    prev = previous or {}
    if previous is None or not _usable(previous):
        start = history_from(today)
    kept_traffic = prev.get("traffic")
    try:
        traffic = load_traffic(settings, start, today)
        profile = load_profile(settings, start, today)
        hour_start = start
        if traffic:
            hour_start = max(start, date.fromisoformat(min(traffic)))
        hours = load_hours(settings, hour_start, today) if hour_start <= today else {}
    except Exception:  # noqa: BLE001
        log.exception("store_dashboard: счётчик Omega недоступен")
        return {
            "traffic": kept_traffic,
            "counter": prev.get("counter"),
            "hours": prev.get("traffic_hours"),
        }
    return {
        "traffic": _merge_days(kept_traffic, traffic, start),
        "counter": _merge_days(prev.get("counter"), profile, start),
        "hours": _merge_days(prev.get("traffic_hours"), hours, start),
    }


def _counter_kwargs(settings: Settings, start: date, today: date, previous: dict | None) -> dict:
    data = _counter(settings, start, today, previous)
    return {"traffic": data["traffic"], "counter": data["counter"], "traffic_hours": data["hours"]}


def _usable(payload: dict | None) -> bool:
    return bool(payload and payload.get("version") == PAYLOAD_VERSION)


def _load_days(fetcher: MsFetcher, start: date, today: date) -> list[dict]:
    sales, returns = collect_retail(fetcher, start, today)
    return build_days(sales, returns, collect_demands(fetcher, start, today))


def build_morning(db: Session, settings: Settings, fetcher: MsFetcher, today: date, previous: dict | None) -> dict:
    floor = history_from(today)
    prev = previous if _usable(previous) else None
    full = (
        prev is None
        or prev.get("history_from") != floor.isoformat()
        or (today - date.fromisoformat(prev["full_day"])).days >= FULL_EVERY_DAYS
    )
    start = floor
    if not full:
        start = min(today - timedelta(days=RECHECK_DAYS), date.fromisoformat(prev["today"]))
        edited = oldest_edited_demand(fetcher, date.fromisoformat(prev["base_day"]) - timedelta(days=1), floor)
        if edited:
            start = min(start, edited)
    days = replace_days([] if full else prev["days"], _load_days(fetcher, start, today), start)
    payload = build_payload(
        days,
        today=today,
        stock=load_stock(fetcher, today, None if full else prev.get("stock")),
        profits=_profits(fetcher, today),
        weekly=_weekly_context(db),
        **_counter_kwargs(settings, start, today, None if full else prev),
    )
    payload["version"] = PAYLOAD_VERSION
    payload["base_day"] = today.isoformat()
    payload["full_day"] = today.isoformat() if full else prev["full_day"]
    return payload


def build_live(db: Session, settings: Settings, fetcher: MsFetcher, today: date, previous: dict) -> dict:
    start = min(today, date.fromisoformat(previous["today"]))
    payload = build_payload(
        replace_days(previous["days"], _load_days(fetcher, start, today), start),
        today=today,
        stock=previous.get("stock") or {},
        profits=_profits(fetcher, today, previous.get("profits")),
        weekly=_weekly_context(db),
        **_counter_kwargs(settings, start - timedelta(days=1), today, previous),
    )
    payload["version"] = PAYLOAD_VERSION
    payload["history_from"] = previous["history_from"]
    payload["base_day"] = previous["base_day"]
    payload["full_day"] = previous["full_day"]
    return payload


def execute_snapshot(settings: Settings, snapshot_id, mode: str = "live") -> None:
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
            today = _today()
            prev_row = latest_done(db)
            previous = prev_row.payload if prev_row else None
            client = _client(settings)
            fetcher = MsFetcher(client)
            if mode == "morning" or not _usable(previous):
                mode = "morning"
                payload = build_morning(db, settings, fetcher, today, previous)
                with _past_lock:
                    _past_profit.clear()
            else:
                payload = build_live(db, settings, fetcher, today, previous)
            row.payload = payload
            row.ms_requests = fetcher.requests
            row.status = "done"
            row.finished_at = _now()
            db.execute(delete(StoreDashboardSnapshot).where(StoreDashboardSnapshot.id != row.id))
            log.info("store_dashboard: %s готов, запросов МойСклад %s", mode, fetcher.requests)
        except Exception as e:  # noqa: BLE001
            log.exception("store_dashboard: снимок упал")
            db.rollback()
            row = db.get(StoreDashboardSnapshot, snapshot_id)
            if row is None:
                return
            row.status = "error"
            row.error = str(e)[:2000]
            row.finished_at = _now()
            db.execute(
                delete(StoreDashboardSnapshot).where(
                    StoreDashboardSnapshot.status == "error", StoreDashboardSnapshot.id != row.id
                )
            )
        db.commit()
    finally:
        if client is not None:
            client.close()
        db.close()
        _run_lock.release()


def refresh_mode(db: Session, *, force: bool = False) -> str | None:
    """Что запускать при открытии экрана или по жесту обновления."""
    done = latest_done(db)
    last = latest_any(db)
    if not force and last and last.status == "error" and last.finished_at:
        if _now() - _aware(last.finished_at) < LIVE_AFTER:
            return None
    if done is None or done.finished_at is None or not _usable(done.payload):
        return "morning"
    age = _now() - _aware(done.finished_at)
    if age < (LIVE_COOLDOWN if force else LIVE_AFTER):
        return None
    return "live"


def morning_due(db: Session) -> bool:
    now = datetime.now(TZ)
    last = latest_any(db)
    if last and last.status == "error" and last.finished_at and _now() - _aware(last.finished_at) < RETRY_AFTER:
        return False
    done = latest_done(db)
    if done is None or not _usable(done.payload):
        return True
    return now.hour >= MORNING_HOUR and done.payload["base_day"] != now.date().isoformat()


def _cached_profit(settings: Settings, spans: list[tuple[date, date]]) -> list[dict | None]:
    if not settings.moysklad_configured:
        return [None] * len(spans)
    out: list[dict | None] = []
    client: MoySkladAnalyticsClient | None = None
    try:
        for span in spans:
            with _past_lock:
                hit = _past_profit.get(span)
            if hit is None:
                client = client or _client(settings, timeout=20)
                hit = _profit(MsFetcher(client), *span)
                with _past_lock:
                    _past_profit[span] = hit
                    while len(_past_profit) > PAST_PROFIT_CACHE:
                        _past_profit.popitem(last=False)
            out.append(hit)
        return out
    except Exception:  # noqa: BLE001
        log.exception("store_dashboard: не удалось получить прибыль за прошлый период")
        return [None] * len(spans)
    finally:
        if client is not None:
            client.close()


def dashboard_response(db: Session, settings: Settings, period: str, on: date | None = None) -> dict[str, Any]:
    status = snapshot_status(db)
    done = latest_done(db)
    body: dict[str, Any] = {
        "status": "running" if status["running"] else ("ready" if done else "empty"),
        "generated_at": status["generated_at"],
        "error": status["error"],
        "period": period,
    }
    if done and done.payload and (_usable(done.payload) or not settings.moysklad_configured):
        payload = done.payload
        today = _today()
        floor = date.fromisoformat(payload.get("history_from") or history_from(today).isoformat())
        if on is not None:
            on = max(floor, min(on, today))
        past_profit: tuple[dict | None, dict | None] = (None, None)
        if is_past(period, today, on):
            start, end = period_bounds(period, today, on)
            base = appg_bounds(start, end)
            if period != "day" and base[0] >= floor:
                cur_p, base_p = _cached_profit(settings, [(start, end), base])
                past_profit = (cur_p, base_p)
            else:
                past_profit = (_cached_profit(settings, [(start, end)])[0], None)
        body["data"] = render_period(payload, period, today, on, past_profit)
    elif not status["running"]:
        body["status"] = "empty"
    return body


def run_refresh_if_due(settings: Settings) -> None:
    if not settings.moysklad_configured:
        return
    db = SessionLocal()
    try:
        mark_stale(db)
        if _running(db) or not morning_due(db):
            return
        row = create_snapshot(db)
        snapshot_id = row.id
    except StoreDashboardBusy:
        return
    finally:
        db.close()
    execute_snapshot(settings, snapshot_id, "morning")
