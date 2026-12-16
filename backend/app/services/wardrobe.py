"""Отложенное и лайки для экрана «Моё».

Вкус (like/dislike) и удержание вещи (favorite/unfavorite) живут отдельными
последними действиями: отложить не затирает лайк и не двигает веса ленты.
"""

from __future__ import annotations

import uuid

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session, selectinload

from app.models import (
    FittingRequest,
    FittingRequestLikedPhoto,
    Interaction,
    Photo,
    PhotoTag,
)

SAVE_ACTIONS = ("favorite", "unfavorite")
TASTE_ACTIONS = ("like", "dislike")
MARK_ACTIONS = SAVE_ACTIONS + TASTE_ACTIONS


def classify_marks(
    rows: list[tuple[uuid.UUID, str]],
) -> tuple[list[uuid.UUID], list[uuid.UUID], list[uuid.UUID]]:
    """rows — (photo_id, action) от новых к старым.

    Возвращает saved, liked, disliked. Одна вещь может быть и отложенной, и лайком.
    """
    saved: list[uuid.UUID] = []
    liked: list[uuid.UUID] = []
    disliked: list[uuid.UUID] = []
    seen_save: set[uuid.UUID] = set()
    seen_taste: set[uuid.UUID] = set()
    for photo_id, action in rows:
        if action in SAVE_ACTIONS:
            if photo_id in seen_save:
                continue
            seen_save.add(photo_id)
            if action == "favorite":
                saved.append(photo_id)
        elif action in TASTE_ACTIONS:
            if photo_id in seen_taste:
                continue
            seen_taste.add(photo_id)
            if action == "like":
                liked.append(photo_id)
            else:
                disliked.append(photo_id)
    return saved, liked, disliked


def _identity_filter(user_id: uuid.UUID | None, session_id: uuid.UUID | None):
    """Профиль и ещё не слитая анонимная сессия этого браузера."""
    parts = []
    if user_id is not None:
        parts.append(Interaction.user_id == user_id)
    if session_id is not None:
        parts.append(
            and_(Interaction.user_id.is_(None), Interaction.session_id == session_id),
        )
    if not parts:
        return None
    if len(parts) == 1:
        return parts[0]
    return or_(*parts)


def marked_id_lists(
    db: Session,
    *,
    user_id: uuid.UUID | None,
    session_id: uuid.UUID | None,
) -> tuple[list[uuid.UUID], list[uuid.UUID], list[uuid.UUID]]:
    identity = _identity_filter(user_id, session_id)
    if identity is None:
        return [], [], []
    rows = db.execute(
        select(Interaction.photo_id, Interaction.action)
        .where(
            identity,
            Interaction.action.in_(MARK_ACTIONS),
        )
        .order_by(Interaction.created_at.desc(), Interaction.id.desc()),
    ).all()
    return classify_marks([(row[0], row[1]) for row in rows])


def product_type_name(photo: Photo) -> str | None:
    for pt in photo.photo_tags or []:
        tag = getattr(pt, "tag", None)
        if tag and tag.type == "product_type" and tag.name and tag.name.strip():
            return tag.name.strip()
    return None


def _photos_by_ids(db: Session, photo_ids: list[uuid.UUID]) -> dict[uuid.UUID, Photo]:
    if not photo_ids:
        return {}
    photos = db.execute(
        select(Photo)
        .where(Photo.id.in_(photo_ids))
        .options(selectinload(Photo.photo_tags).selectinload(PhotoTag.tag)),
    ).scalars().unique().all()
    return {photo.id: photo for photo in photos}


def handed_photo_ids(db: Session, *, user_id: uuid.UUID | None) -> set[uuid.UUID]:
    if user_id is None:
        return set()
    rows = db.execute(
        select(FittingRequestLikedPhoto.photo_id)
        .join(FittingRequest, FittingRequest.id == FittingRequestLikedPhoto.request_id)
        .where(
            FittingRequest.user_id == user_id,
            FittingRequestLikedPhoto.photo_id.is_not(None),
        ),
    ).all()
    return {row[0] for row in rows if row[0] is not None}


def photo_card(photo: Photo, *, handed: bool) -> dict:
    return {
        "id": photo.id,
        "url": photo.url,
        "gender": photo.gender,
        "brand": photo.brand,
        "product_type": product_type_name(photo),
        "card_caption": photo.card_caption,
        "handed_over": handed,
    }


def load_wardrobe(
    db: Session,
    *,
    user_id: uuid.UUID | None,
    session_id: uuid.UUID | None,
) -> dict:
    saved_ids, liked_ids, disliked_ids = marked_id_lists(
        db, user_id=user_id, session_id=session_id,
    )
    saved_set = set(saved_ids)
    # В «Нравится» не дублируем то, что уже отложили — отложенное сильнее.
    liked_only = [pid for pid in liked_ids if pid not in saved_set]
    by_id = _photos_by_ids(db, [*saved_ids, *liked_only])
    handed = handed_photo_ids(db, user_id=user_id)

    def cards(ids: list[uuid.UUID]) -> list[dict]:
        out = []
        for pid in ids:
            photo = by_id.get(pid)
            if photo is None or not photo.url:
                continue
            out.append(photo_card(photo, handed=pid in handed))
        return out

    return {
        "saved": cards(saved_ids),
        "liked": cards(liked_only),
        "disliked_ids": disliked_ids,
    }


def attach_request_photos(
    db: Session,
    request: FittingRequest,
    photo_ids: list[uuid.UUID],
    *,
    user_id: uuid.UUID | None,
    session_id: uuid.UUID | None,
) -> list[str]:
    """В заявку попадают только вещи, которые этот человек лайкнул или отложил."""
    if not photo_ids or (user_id is None and session_id is None):
        return []
    saved_ids, liked_ids, _disliked = marked_id_lists(
        db, user_id=user_id, session_id=session_id,
    )
    allowed = set(saved_ids) | set(liked_ids)
    chosen: list[uuid.UUID] = []
    seen: set[uuid.UUID] = set()
    for pid in photo_ids:
        if pid in seen or pid not in allowed:
            continue
        seen.add(pid)
        chosen.append(pid)
    if not chosen:
        return []
    rows = db.execute(
        select(Photo.id, Photo.url).where(Photo.id.in_(chosen)),
    ).all()
    urls_by_id = {row[0]: row[1] for row in rows}
    attached: list[str] = []
    for pid in chosen:
        url = urls_by_id.get(pid)
        if not url:
            continue
        db.add(
            FittingRequestLikedPhoto(
                request_id=request.id,
                photo_id=pid,
                photo_url=url,
            ),
        )
        attached.append(url)
    return attached
