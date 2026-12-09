"""Спрос от продавцов: свой дневной чат в work PWA и общий журнал для суперпользователя."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import AdminPrincipal, get_admin_principal, require_superuser
from app.models.a_client import AClient
from app.models.staff_feedback import StaffFeedback
from app.schemas.staff_feedback import (
    StaffFeedbackClientIn,
    StaffFeedbackListOut,
    StaffFeedbackMergeIn,
    StaffFeedbackOut,
    StaffFeedbackStatsOut,
    StaffFeedbackTextIn,
)
from app.services.a_clients import merge_feedback, set_feedback_client, split_thread
from app.services.max_notify import send_staff_feedback_notification
from app.services.staff_feedback import (
    author_identity,
    feedback_dict,
    feedback_dicts,
    feedback_stats,
    is_own,
    list_feedback,
    own_filter,
    today_start,
)

router = APIRouter(prefix="/admin/staff-feedback", tags=["admin-staff-feedback"])


@router.get("/mine", response_model=list[StaffFeedbackOut])
def list_my_feedback(
    db: Session = Depends(get_db),
    principal: AdminPrincipal = Depends(get_admin_principal),
) -> list[dict]:
    rows = db.scalars(
        select(StaffFeedback)
        .where(own_filter(principal), StaffFeedback.created_at >= today_start())
        .order_by(StaffFeedback.created_at)
    ).all()
    return [feedback_dict(r) for r in rows]


@router.post("/mine", response_model=StaffFeedbackOut, status_code=201)
def create_my_feedback(
    body: StaffFeedbackTextIn,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    principal: AdminPrincipal = Depends(get_admin_principal),
) -> dict:
    user_id, label = author_identity(principal)
    row = StaffFeedback(author_user_id=user_id, author_label=label, text=body.text)
    db.add(row)
    db.commit()
    db.refresh(row)
    if user_id is not None and row.created_at is not None:
        background_tasks.add_task(
            send_staff_feedback_notification,
            feedback_id=row.id,
            author_label=row.author_label,
            text=row.text,
            created_at=row.created_at,
        )
    return feedback_dict(row)


@router.patch("/mine/{feedback_id}", response_model=StaffFeedbackOut)
def update_my_feedback(
    feedback_id: uuid.UUID,
    body: StaffFeedbackTextIn,
    db: Session = Depends(get_db),
    principal: AdminPrincipal = Depends(get_admin_principal),
) -> dict:
    row = db.get(StaffFeedback, feedback_id)
    if row is None or not is_own(row, principal) or row.created_at < today_start():
        raise HTTPException(status_code=404, detail="Сообщение не найдено")
    row.text = body.text
    row.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(row)
    return feedback_dict(row)


@router.get("", response_model=StaffFeedbackListOut)
def list_all_feedback(
    db: Session = Depends(get_db),
    _p: AdminPrincipal = Depends(require_superuser),
    author_user_id: uuid.UUID | None = Query(None),
    date_from: date | None = Query(None),
    date_to: date | None = Query(None),
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
) -> dict:
    rows, total = list_feedback(
        db,
        author_user_id=author_user_id,
        date_from=date_from,
        date_to=date_to,
        skip=skip,
        limit=limit,
    )
    return {
        "items": feedback_dicts(db, rows),
        "total": total,
        "skip": skip,
        "limit": limit,
    }


@router.post("/threads")
def merge_staff_feedback(
    body: StaffFeedbackMergeIn,
    db: Session = Depends(get_db),
    _p: AdminPrincipal = Depends(require_superuser),
) -> dict:
    try:
        thread_id = merge_feedback(db, body.ids)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.commit()
    return {"thread_id": str(thread_id)}


@router.post("/threads/{thread_id}/split")
def split_staff_feedback(
    thread_id: uuid.UUID,
    db: Session = Depends(get_db),
    _p: AdminPrincipal = Depends(require_superuser),
) -> dict:
    try:
        count = split_thread(db, thread_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    db.commit()
    return {"split": count}


@router.patch("/{feedback_id}/client", response_model=StaffFeedbackOut)
def bind_staff_feedback_client(
    feedback_id: uuid.UUID,
    body: StaffFeedbackClientIn,
    db: Session = Depends(get_db),
    _p: AdminPrincipal = Depends(require_superuser),
) -> dict:
    try:
        row = set_feedback_client(db, feedback_id, body.client_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    db.commit()
    db.refresh(row)
    name = db.get(AClient, row.client_id).name if row.client_id else None
    return feedback_dict(row, name)


@router.get("/stats", response_model=StaffFeedbackStatsOut)
def staff_feedback_stats(
    db: Session = Depends(get_db),
    _p: AdminPrincipal = Depends(require_superuser),
    date_from: date | None = Query(None),
    date_to: date | None = Query(None),
) -> dict:
    return {"items": feedback_stats(db, date_from=date_from, date_to=date_to)}
