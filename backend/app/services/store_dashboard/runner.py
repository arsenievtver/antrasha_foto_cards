"""Сборка и хранение снимка дашборда магазина.

Утром собирается база, в часы бутика раз в 10 минут и по жесту обновляется только сегодняшний день.
Чтение экрана ничего не запускает и в МойСклад не ходит.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import delete, select, update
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
    collect_returns,
    collect_sales,
    load_stock,
    oldest_edited_demand,
    profit_window,
)
from app.services.store_dashboard.hours import TZ, live_due
from app.services.store_dashboard.intakes import load_season_intakes
from app.services.weekly_insight.compute import season_bounds
from app.services.store_dashboard.periods import PERIODS, appg_bounds, history_from, is_past, period_bounds
from app.services.store_dashboard.traffic import TIMEOUT_SEC as OMEGA_TIMEOUT_SEC
from app.services.store_dashboard.traffic import load_hours, load_profile, load_traffic
from app.services.warehouse_analytics.constants import STORE_ANTRASHA_ID
from app.services.warehouse_analytics.ms_client import MoySkladAnalyticsClient, MoySkladAnalyticsError
from app.services.weekly_insight.fetch import HTTP_TIMEOUT_SEC, MsFetcher

log = logging.getLogger("app.store_dashboard.runner")

STALE_AFTER = timedelta(hours=2)
LIVE_COOLDOWN = timedelta(seconds=10)
LIVE_TIMEOUT_SEC = 15.0
LIVE_OMEGA_TIMEOUT_SEC = 8.0
LIVE_WAIT_SEC = 40.0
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


def morning_error(db: Session) -> StoreDashboardSnapshot | None:
    """Строку error оставляет только утренняя сборка. Сбой живого обновления лежит в error строки done."""
    return db.scalars(
        select(StoreDashboardSnapshot)
        .where(StoreDashboardSnapshot.status == "error")
        .order_by(StoreDashboardSnapshot.finished_at.desc())
        .limit(1)
    ).first()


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


def is_running(db: Session) -> bool:
    return db.scalar(select(StoreDashboardSnapshot.id).where(StoreDashboardSnapshot.status == "running").limit(1)) is not None


def board_ready(db: Session) -> bool:
    done = latest_done(db)
    return done is not None and _usable(done.payload)


def create_snapshot(db: Session) -> StoreDashboardSnapshot:
    mark_stale(db)
    if is_running(db):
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


def _quick_fetcher(client: MoySkladAnalyticsClient) -> MsFetcher:
    """Для запросов, которых ждёт человек: короткий повтор вместо минуты ожидания."""
    return MsFetcher(client, rate_retries=2, network_retries=1, network_pause=2.0)


def _profit(fetcher: MsFetcher, start: date, end: date) -> dict:
    return profit_window(fetcher, start, end, store_id=STORE_ANTRASHA_ID)


def _live_profits(previous: dict | None, today: date, today_profit: dict) -> dict:
    """Днём меняется только сегодняшняя часть. Если базы на сегодня ещё нет, периоды ждут утренней сборки."""
    if previous and previous.get("day") == today.isoformat():
        return {**previous, "today": today_profit}
    return {"day": today.isoformat(), "closed": {"day": None}, "base": {}, "today": today_profit}


def _profits(fetcher: MsFetcher, today: date) -> dict:
    """Закрытая часть периодов по вчера и отдельно сегодняшний день."""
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


def _counter(
    settings: Settings,
    start: date,
    today: date,
    previous: dict | None,
    timeout: float = OMEGA_TIMEOUT_SEC,
) -> dict:
    """Дневной трафик, пол, время в бутике и почасовые входы."""
    empty = {"traffic": None, "counter": None, "hours": None}
    if not settings.omega_configured:
        return empty
    prev = previous or {}
    if previous is None or not _usable(previous):
        start = history_from(today)
    kept_traffic = prev.get("traffic")
    try:
        traffic = load_traffic(settings, start, today, timeout=timeout)
        profile = load_profile(settings, start, today, timeout=timeout)
        hour_start = start
        if traffic:
            hour_start = max(start, date.fromisoformat(min(traffic)))
        hours = load_hours(settings, hour_start, today, timeout=timeout) if hour_start <= today else {}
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


def _counter_kwargs(
    settings: Settings,
    start: date,
    today: date,
    previous: dict | None,
    timeout: float = OMEGA_TIMEOUT_SEC,
) -> dict:
    data = _counter(settings, start, today, previous, timeout=timeout)
    return {"traffic": data["traffic"], "counter": data["counter"], "traffic_hours": data["hours"]}


def _usable(payload: dict | None) -> bool:
    return bool(payload and payload.get("version") == PAYLOAD_VERSION)


def _empty_intakes(today: date) -> dict:
    start, code = season_bounds(today)
    return {
        "season_from": start.isoformat(),
        "season_code": code,
        "as_of": today.isoformat(),
        "shipments": 0,
        "arrived": 0,
        "sold": 0,
        "written_off": 0,
        "left": 0,
        "left_cost": 0,
        "sold_pct": None,
        "days": None,
        "brands": [],
        "ready": False,
    }


def intakes_ready(payload: dict | None) -> bool:
    block = (payload or {}).get("intakes")
    if not isinstance(block, dict) or block.get("ready") is False:
        return False
    if block.get("calc") != 2:
        return False
    return bool(block.get("brands")) or block.get("ready") is True


def _intakes(fetcher: MsFetcher, today: date, previous: dict | None) -> dict:
    try:
        return load_season_intakes(fetcher, today)
    except Exception:  # noqa: BLE001
        log.exception("store_dashboard: поставки сезона не собрались")
        kept = (previous or {}).get("intakes")
        return kept if intakes_ready({"intakes": kept}) else _empty_intakes(today)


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
    payload["intakes"] = _intakes(fetcher, today, prev)
    return payload


def build_live(settings: Settings, today: date, previous: dict, weekly: dict) -> tuple[dict, int]:
    """Сегодняшний день: четыре запроса в МойСклад и счётчик одновременно. К базе не обращается.

    МойСклад разрешает пять параллельных запросов на пользователя, поэтому больше четырёх не запускаем.
    """
    start = min(today, date.fromisoformat(previous["today"]))
    spent: dict[str, float] = {}
    counts: list[int] = []
    guard = threading.Lock()

    def ms(name: str, work: Callable[[MsFetcher], Any]) -> Any:
        client = _client(settings, timeout=LIVE_TIMEOUT_SEC)
        fetcher = _quick_fetcher(client)
        began = time.monotonic()
        try:
            return work(fetcher)
        finally:
            with guard:
                spent[name] = round(time.monotonic() - began, 1)
                counts.append(fetcher.requests)
            client.close()

    with ThreadPoolExecutor(max_workers=5) as pool:
        sales = pool.submit(ms, "чеки", lambda f: collect_sales(f, start, today))
        returns = pool.submit(ms, "возвраты", lambda f: collect_returns(f, start, today))
        demands = pool.submit(ms, "отгрузки", lambda f: collect_demands(f, start, today))
        profit = pool.submit(ms, "прибыль", lambda f: _profit(f, today, today))
        counter = pool.submit(
            _counter_kwargs,
            settings,
            start - timedelta(days=1),
            today,
            previous,
            LIVE_OMEGA_TIMEOUT_SEC,
        )
        days = build_days(sales.result(), returns.result(), demands.result())
        today_profit = profit.result()
        counter_kwargs = counter.result()
    log.info("store_dashboard: запросы дня, секунд: %s", spent)

    payload = build_payload(
        replace_days(previous["days"], days, start),
        today=today,
        stock=previous.get("stock") or {},
        profits=_live_profits(previous.get("profits"), today, today_profit),
        weekly=weekly,
        **counter_kwargs,
    )
    payload["version"] = PAYLOAD_VERSION
    payload["history_from"] = previous["history_from"]
    payload["base_day"] = previous["base_day"]
    payload["full_day"] = previous["full_day"]
    if isinstance(previous.get("intakes"), dict):
        payload["intakes"] = previous["intakes"]
    return payload, sum(counts)


def _error_text(e: Exception) -> str:
    if isinstance(e, MoySkladAnalyticsError):
        return f"МойСклад не ответил ({f'код {e.status}' if e.status else 'нет связи'})"
    return str(e)[:500]


def refresh_intakes(settings: Settings) -> None:
    """Добирает продажи поставок, если снимок продаж уже есть, а поставок ещё нет."""
    if not _run_lock.acquire(timeout=LIVE_WAIT_SEC):
        return
    client: MoySkladAnalyticsClient | None = None
    try:
        with SessionLocal() as db:
            done = latest_done(db)
            if done is None or not _usable(done.payload) or intakes_ready(done.payload):
                return
            previous = done.payload
        if not settings.moysklad_configured:
            return
        client = _client(settings)
        fetcher = MsFetcher(client)
        intakes = load_season_intakes(fetcher, _today())
        with SessionLocal() as db:
            done = latest_done(db)
            if done is None or not _usable(done.payload):
                return
            payload = {**done.payload, "intakes": intakes}
            row = StoreDashboardSnapshot(
                status="done", payload=payload, ms_requests=fetcher.requests, started_at=_now(), finished_at=_now()
            )
            db.add(row)
            db.flush()
            db.execute(
                delete(StoreDashboardSnapshot).where(
                    StoreDashboardSnapshot.status == "done", StoreDashboardSnapshot.id != row.id
                )
            )
            db.commit()
        log.info("store_dashboard: поставки сезона добраны, запросов МойСклад %s", fetcher.requests)
    except Exception:  # noqa: BLE001
        log.exception("store_dashboard: поставки сезона не добрались")
    finally:
        if client is not None:
            client.close()
        _run_lock.release()


def refresh_live(settings: Settings) -> None:
    """Обновить сегодняшний день и дождаться результата.

    Одновременные вызовы ждут первого и берут его данные. При сбое остаются прежние цифры и прежнее время,
    текст ошибки пишется в ту же строку done.
    """
    asked = _now()
    if not _run_lock.acquire(timeout=LIVE_WAIT_SEC):
        return  # идёт утренняя сборка, её видно по строке running
    try:
        with SessionLocal() as db:
            done = latest_done(db)
            if done is None or not _usable(done.payload) or done.finished_at is None:
                return
            if _aware(done.finished_at) > asked - LIVE_COOLDOWN:
                return
            previous = done.payload
            weekly = _weekly_context(db)
        began = time.monotonic()
        try:
            payload, requests = build_live(settings, _today(), previous, weekly)
        except Exception as e:  # noqa: BLE001
            log.exception("store_dashboard: живое обновление упало за %.1f с", time.monotonic() - began)
            with SessionLocal() as db:
                db.execute(
                    update(StoreDashboardSnapshot)
                    .where(StoreDashboardSnapshot.status == "done")
                    .values(error=_error_text(e))
                )
                db.commit()
            return
        with SessionLocal() as db:
            row = StoreDashboardSnapshot(
                status="done", payload=payload, ms_requests=requests, started_at=asked, finished_at=_now()
            )
            db.add(row)
            db.flush()
            db.execute(
                delete(StoreDashboardSnapshot).where(
                    StoreDashboardSnapshot.status == "done", StoreDashboardSnapshot.id != row.id
                )
            )
            db.commit()
        log.info("store_dashboard: день обновлён за %.1f с, запросов МойСклад %s", time.monotonic() - began, requests)
    finally:
        _run_lock.release()


def execute_snapshot(settings: Settings, snapshot_id) -> None:
    """Утренняя сборка. Ждёт, пока закончится живое обновление, поэтому строка running не остаётся бесхозной."""
    with _run_lock:
        db = SessionLocal()
        client: MoySkladAnalyticsClient | None = None
        try:
            row = db.get(StoreDashboardSnapshot, snapshot_id)
            if row is None:
                return
            try:
                if not settings.moysklad_configured:
                    raise RuntimeError("Не задан MOYSKLAD_TOKEN")
                prev_row = latest_done(db)
                client = _client(settings)
                fetcher = MsFetcher(client)
                payload = build_morning(db, settings, fetcher, _today(), prev_row.payload if prev_row else None)
                with _past_lock:
                    _past_profit.clear()
                row.payload = payload
                row.ms_requests = fetcher.requests
                row.status = "done"
                row.error = None
                row.finished_at = _now()
                db.execute(delete(StoreDashboardSnapshot).where(StoreDashboardSnapshot.id != row.id))
                log.info("store_dashboard: утренняя база готова, запросов МойСклад %s", fetcher.requests)
            except Exception as e:  # noqa: BLE001
                log.exception("store_dashboard: утренняя сборка упала")
                db.rollback()
                row = db.get(StoreDashboardSnapshot, snapshot_id)
                if row is None:
                    return
                row.status = "error"
                row.error = _error_text(e)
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


def next_job(payload: dict | None, done_at: datetime | None, failed_at: datetime | None, now: datetime) -> str | None:
    """Что пора запустить планировщику: morning, intakes, live или ничего."""
    local = now.astimezone(TZ)
    usable = _usable(payload)
    need_base = not usable or (local.hour >= MORNING_HOUR and payload["base_day"] != local.date().isoformat())
    if need_base and (failed_at is None or now - failed_at >= RETRY_AFTER):
        return "morning"
    if usable and not intakes_ready(payload):
        return "intakes"
    if usable and done_at is not None and live_due(done_at, now):
        return "live"
    return None


def _span_profits(settings: Settings, spans: list[tuple[date, date]], *, load: bool) -> list[dict | None]:
    """Прибыль прошлых периодов: из памяти, а с load=True недостающая запрашивается в МойСклад."""
    with _past_lock:
        found = [_past_profit.get(span) for span in spans]
    if not load or None not in found or not settings.moysklad_configured:
        return found
    client = _client(settings, timeout=LIVE_TIMEOUT_SEC)
    try:
        for i, span in enumerate(spans):
            if found[i] is None:
                found[i] = _profit(_quick_fetcher(client), *span)
                with _past_lock:
                    _past_profit[span] = found[i]
                    while len(_past_profit) > PAST_PROFIT_CACHE:
                        _past_profit.popitem(last=False)
    except Exception:  # noqa: BLE001
        log.exception("store_dashboard: не удалось получить прибыль за прошлый период")
    finally:
        client.close()
    return found


def _read(db: Session, settings: Settings) -> tuple[dict[str, Any], dict | None]:
    """Шапка ответа и данные снимка. Ничего не запускает."""
    done = latest_done(db)
    payload = done.payload if done else None
    if payload and not _usable(payload) and settings.moysklad_configured:
        payload = None
    failed = morning_error(db)
    head = {
        "status": "running" if is_running(db) else ("ready" if payload else "empty"),
        "generated_at": done.finished_at.isoformat() if payload and done and done.finished_at else None,
        "error": (done.error if done else None) or (failed.error if failed else None),
    }
    return head, payload


def board_response(db: Session, settings: Settings) -> dict[str, Any]:
    """Все пять текущих периодов на день снимка."""
    head, payload = _read(db, settings)
    return {**head, "periods": {p: render_period(payload, p) for p in PERIODS} if payload else None}


def dashboard_response(
    db: Session, settings: Settings, period: str, on: date | None = None, *, load_profit: bool = True
) -> dict[str, Any]:
    """Один период, в том числе прошлый. С load_profit=False в МойСклад не ходит."""
    body, payload = _read(db, settings)
    body["period"] = period
    if payload is None:
        return body
    db.close()  # прибыль прошлого периода может ждать МойСклад, соединение на это время не нужно
    today = date.fromisoformat(payload["today"])
    floor = date.fromisoformat(payload.get("history_from") or history_from(today).isoformat())
    if on is not None:
        on = max(floor, min(on, today))
    past_profit: tuple[dict | None, dict | None] = (None, None)
    if is_past(period, today, on):
        start, end = period_bounds(period, today, on)
        base = appg_bounds(start, end)
        spans = [(start, end)] + ([base] if period != "day" and base[0] >= floor else [])
        found = _span_profits(settings, spans, load=load_profit)
        past_profit = (found[0], found[1] if len(found) > 1 else None)
        body["profit_pending"] = not load_profit and settings.moysklad_configured and None in found
    body["data"] = render_period(payload, period, today, on, past_profit)
    return body


def run_refresh_if_due(settings: Settings) -> None:
    """Раз в 5 минут: утренняя база, добор поставок сезона или сегодняшний день в часы бутика."""
    if not settings.moysklad_configured:
        return
    job: str | None = None
    snapshot_id = None
    with SessionLocal() as db:
        mark_stale(db)
        if is_running(db):
            return
        done = latest_done(db)
        failed = morning_error(db)
        job = next_job(
            done.payload if done else None,
            _aware(done.finished_at) if done and done.finished_at else None,
            _aware(failed.finished_at) if failed and failed.finished_at else None,
            _now(),
        )
        if job == "morning":
            try:
                snapshot_id = create_snapshot(db).id
            except StoreDashboardBusy:
                return
    if job == "morning" and snapshot_id is not None:
        execute_snapshot(settings, snapshot_id)
    elif job == "intakes":
        refresh_intakes(settings)
    elif job == "live":
        refresh_live(settings)
