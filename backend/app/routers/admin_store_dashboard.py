"""Дашборд магазина для суперпользователя в приложении work."""

from __future__ import annotations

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
    needs_refresh,
    snapshot_status,
)

router = APIRouter(prefix="/admin/store-dashboard", tags=["admin-store-dashboard"])


def _kick_refresh(background: BackgroundTasks, db: Session) -> None:
    if not settings.moysklad_configured:
        return
    status = snapshot_status(db)
    if status["running"]:
        return
    if status["ready"] and not needs_refresh(db):
        return
    try:
        row = create_snapshot(db)
    except StoreDashboardBusy:
        return
    background.add_task(execute_snapshot, settings, row.id)


@router.get("")
def get_dashboard(
    background: BackgroundTasks,
    db: Session = Depends(get_db),
    _p: AdminPrincipal = Depends(require_superuser),
    period: str = Query("season"),
) -> dict:
    if period not in PERIODS:
        raise HTTPException(status_code=400, detail="Период: day, week, month, season или year")
    _kick_refresh(background, db)
    body = dashboard_response(db, period)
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
    try:
        row = create_snapshot(db)
    except StoreDashboardBusy as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    background.add_task(execute_snapshot, settings, row.id)
    return {"status": "running", "id": str(row.id)}
