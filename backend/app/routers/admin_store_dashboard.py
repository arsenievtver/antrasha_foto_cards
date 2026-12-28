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
    create_snapshot,
    dashboard_response,
    execute_snapshot,
    mark_stale,
    refresh_mode,
)

router = APIRouter(prefix="/admin/store-dashboard", tags=["admin-store-dashboard"])


def _kick_refresh(background: BackgroundTasks, db: Session, *, force: bool = False) -> bool:
    if not settings.moysklad_configured:
        return False
    mark_stale(db)
    mode = refresh_mode(db, force=force)
    if mode is None:
        return False
    try:
        row = create_snapshot(db)
    except StoreDashboardBusy:
        return True
    background.add_task(execute_snapshot, settings, row.id, mode)
    return True


@router.get("")
def get_dashboard(
    background: BackgroundTasks,
    db: Session = Depends(get_db),
    _p: AdminPrincipal = Depends(require_superuser),
    period: str = Query("season"),
    on: date | None = Query(None),
) -> dict:
    if period not in PERIODS:
        raise HTTPException(status_code=400, detail="Период: day, week, month, season или year")
    _kick_refresh(background, db)
    body = dashboard_response(db, settings, period, on)
    if not body.get("data") and not settings.moysklad_configured:
        body["error"] = body.get("error") or "МойСклад не подключён"
    return body


@router.post("/refresh", status_code=202)
def refresh_dashboard(
    background: BackgroundTasks,
    db: Session = Depends(get_db),
    _p: AdminPrincipal = Depends(require_superuser),
) -> dict:
    if not settings.moysklad_configured:
        raise HTTPException(status_code=400, detail="МойСклад не подключён")
    started = _kick_refresh(background, db, force=True)
    return {"status": "running" if started else "ready"}
