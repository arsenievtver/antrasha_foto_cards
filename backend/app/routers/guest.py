import logging
import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import get_session_or_404
from app.models import FittingRequest
from app.schemas.auth import (
    FittingRequestCreateResponse,
    GuestFittingRequestCreateRequest,
)
from app.services.max_notify import send_fitting_request_notification
from app.services.wardrobe import attach_request_photos
from app.utils.phone import normalize_ru_phone

log = logging.getLogger("app.api.guest")

router = APIRouter(tags=["guest"])


def _guest_session_id(db: Session, raw: str | None) -> uuid.UUID:
    if not raw or not raw.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Header X-Session-Id is required",
        )
    try:
        session_id = uuid.UUID(raw.strip())
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid X-Session-Id",
        ) from exc
    get_session_or_404(db, session_id)
    return session_id


@router.post("/guest/fitting-request", response_model=FittingRequestCreateResponse)
def create_guest_fitting_request(
    body: GuestFittingRequestCreateRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    x_session_id: str | None = Header(None, alias="X-Session-Id"),
) -> FittingRequestCreateResponse:
    normalized = normalize_ru_phone(body.phone)
    if not normalized:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Укажите корректный номер телефона (РФ, 10 или 11 цифр)",
        )
    note_parts: list[str] = []
    if body.note and body.note.strip():
        note_parts.append(body.note.strip())
    note_parts.append("Источник: гость, без регистрации")
    note = " | ".join(note_parts)
    session_id = _guest_session_id(db, x_session_id) if body.photo_ids else None

    fr = FittingRequest(
        user_id=None,
        display_name=None,
        phone=normalized,
        likes=0,
        total=0,
        match_rate=0.0,
        note=note,
        status="new",
    )
    db.add(fr)
    db.flush()
    liked_urls: list[str] = []
    if session_id is not None:
        liked_urls = attach_request_photos(
            db,
            fr,
            list(body.photo_ids),
            user_id=None,
            session_id=session_id,
        )
    db.commit()
    db.refresh(fr)
    log.info("POST /guest/fitting-request request_id=%s phone=%s", fr.id, normalized)
    background_tasks.add_task(
        send_fitting_request_notification,
        request_id=fr.id,
        display_name=fr.display_name,
        phone=fr.phone,
        likes=fr.likes,
        total=fr.total,
        match_rate=fr.match_rate,
        note=fr.note,
        is_guest=True,
        liked_photo_urls=liked_urls,
        created_at=fr.created_at,
    )
    return FittingRequestCreateResponse(request_id=fr.id, status=fr.status)
