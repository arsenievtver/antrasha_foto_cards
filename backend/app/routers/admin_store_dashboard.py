"""Дашборд магазина для суперпользователя в приложении work."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.deps import AdminPrincipal, require_superuser
from app.services.store_dashboard.periods import PERIODS
from app.services.store_dashboard.runner import (
    StoreDashboardBusy,
    board_ready,
    board_response,
    create_snapshot,
    dashboard_response,
    execute_snapshot,
    intakes_ready,
    is_running,
    latest_done,
    mark_stale,
    refresh_intakes,
    refresh_live,
)

router = APIRouter(prefix="/admin/store-dashboard", tags=["admin-store-dashboard"])


@router.get("")
def get_dashboard(
    db: Session = Depends(get_db),
    _p: AdminPrincipal = Depends(require_superuser),
    period: str | None = Query(None),
    on: date | None = Query(None),
    profit: bool = Query(True),
) -> dict:
    """Без period — все текущие периоды сразу. С period — один, в том числе прошлый."""
    if period is None:
        body = board_response(db, settings)
    elif period in PERIODS:
        body = dashboard_response(db, settings, period, on, load_profit=profit)
    else:
        raise HTTPException(status_code=400, detail="Период: day, week, month, season или year")
    if not settings.moysklad_configured and not (body.get("periods") or body.get("data")):
        body["error"] = body.get("error") or "МойСклад не подключён"
    return body


@router.post("/refresh")
def refresh_dashboard(
    background: BackgroundTasks,
    db: Session = Depends(get_db),
    _p: AdminPrincipal = Depends(require_superuser),
) -> dict:
    """Обновляет сегодняшний день и возвращает то же, что GET без period."""
    if not settings.moysklad_configured:
        raise HTTPException(status_code=400, detail="МойСклад не подключён")
    mark_stale(db)
    if not is_running(db):
        if board_ready(db):
            done = latest_done(db)
            if done is not None and not intakes_ready(done.payload):
                background.add_task(refresh_intakes, settings)
            else:
                db.close()  # пока отвечает МойСклад, соединение не держим
                refresh_live(settings)
        else:
            try:
                background.add_task(execute_snapshot, settings, create_snapshot(db).id)
            except StoreDashboardBusy:
                pass
    body = board_response(db, settings)
    db.close()  # зависимость закроет сессию только после фоновой сборки
    return body
