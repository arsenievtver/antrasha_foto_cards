"""Modal video: ролики /watch/{slug} для hero и лендингов."""

from __future__ import annotations

import base64
import binascii
import uuid
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.deps import AdminPrincipal
from app.mcp_procurement.registry import SCOPE_WRITE, ToolArgumentError, tool
from app.models.modal_video import ModalVideo
from app.routers import admin_modal_videos
from app.schemas.modal_video import (
    AdminModalVideoCreateRequest,
    AdminModalVideoUpdateRequest,
)
from app.services.modal_video import validate_slug
from app.services.modal_video_ingest import (
    ingest_modal_poster_bytes,
    ingest_modal_video_bytes,
    normalize_video_ext,
)
from app.services.modal_video_storage import delete_modal_poster_file, delete_modal_video_file
from app.services.mcp_keys import McpActor

_ADS = AdminPrincipal(role="superuser", user=None)
_UUID = {"type": "string", "format": "uuid"}
_SLUG = {
    "type": "string",
    "description": "Латиница, цифры, дефис. Путь в приложении: /watch/{slug}",
}
_CTA = {
    "type": "string",
    "enum": ["close", "lead"],
    "description": "close — закрыть; lead — форма заявки на примерку",
}

_ALLOWED_VIDEO_EXT = {".mp4", ".mov", ".webm", ".m4v", ".qt", ".quicktime"}


def _dump(value):
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    return value


def _detail(exc: HTTPException) -> str:
    detail = exc.detail
    if isinstance(detail, str):
        return detail
    return str(detail)


def _run(db: Session, fn, *args, **kwargs):
    kwargs["db"] = db
    kwargs["_su"] = _ADS
    try:
        return _dump(fn(*args, **kwargs))
    except HTTPException as exc:
        db.rollback()
        raise ToolArgumentError(_detail(exc)) from exc


def _uuid(value: str, name: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError) as exc:
        raise ToolArgumentError(f"{name} должен быть UUID") from exc


def _decode_image_file(content_base64: str, filename: str, max_bytes: int) -> bytes:
    raw = (content_base64 or "").strip()
    if raw.startswith("data:") and "," in raw:
        raw = raw.split(",", 1)[1]
    try:
        data = base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ToolArgumentError("content_base64: неверная base64-строка") from exc
    if len(data) > max_bytes:
        raise ToolArgumentError(
            f"Файл больше {max_bytes // (1024 * 1024)} МБ"
        )
    ext = Path(filename or "").suffix.lower()
    allowed = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif"}
    if ext not in allowed:
        raise ToolArgumentError(
            f"filename: допустимые расширения {', '.join(sorted(allowed))}"
        )
    return data


def _decode_video(content_base64: str, filename: str) -> tuple[str, bytes]:
    raw = (content_base64 or "").strip()
    if raw.startswith("data:") and "," in raw:
        raw = raw.split(",", 1)[1]
    try:
        data = base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ToolArgumentError("content_base64: неверная base64-строка") from exc
    max_bytes = settings.modal_video_max_file_bytes
    if len(data) > max_bytes:
        raise ToolArgumentError(
            f"Видео больше {max_bytes // (1024 * 1024)} МБ — загрузите через админку или сожмите"
        )
    ext = normalize_video_ext(filename)
    if ext not in {".mp4", ".mov", ".webm", ".m4v", ".qt"}:
        base_ext = Path(filename or "").suffix.lower()
        if base_ext not in _ALLOWED_VIDEO_EXT:
            raise ToolArgumentError(
                f"filename: допустимые расширения {', '.join(sorted(_ALLOWED_VIDEO_EXT))}"
            )
    return ext, data


def _row_out(row: ModalVideo) -> dict:
    from app.schemas.modal_video import AdminModalVideoOut

    return _dump(AdminModalVideoOut.model_validate(row))


@tool(
    "list_modal_videos",
    "Библиотека роликов модалки /watch/{slug}: slug, заголовок, текст, url, CTA.",
    {"type": "object", "properties": {}, "required": []},
)
def list_modal_videos(db: Session, _actor: McpActor):
    return _run(db, admin_modal_videos.list_videos)


@tool(
    "get_modal_video",
    "Один ролик по video_id (UUID из list_modal_videos).",
    {
        "type": "object",
        "properties": {"video_id": _UUID},
        "required": ["video_id"],
    },
)
def get_modal_video(db: Session, _actor: McpActor, *, video_id: str):
    row = db.get(ModalVideo, _uuid(video_id, "video_id"))
    if row is None:
        raise ToolArgumentError("Видео не найдено")
    return _row_out(row)


@tool(
    "get_modal_video_by_slug",
    "Один ролик по slug (тот же, что в /watch/bijouterie).",
    {
        "type": "object",
        "properties": {"slug": _SLUG},
        "required": ["slug"],
    },
)
def get_modal_video_by_slug(db: Session, _actor: McpActor, *, slug: str):
    try:
        normalized = validate_slug(slug)
    except ValueError as exc:
        raise ToolArgumentError(str(exc)) from exc
    row = db.scalar(select(ModalVideo).where(ModalVideo.slug == normalized))
    if row is None:
        raise ToolArgumentError("Видео с таким slug не найдено")
    return _row_out(row)


@tool(
    "create_modal_video",
    "Создать карточку ролика. Файл — upload_modal_video_file, постер — upload_modal_video_poster "
    "(или постер из первого кадра при загрузке видео, если есть ffmpeg). "
    "Hero: link_url /watch/{slug}.",
    {
        "type": "object",
        "properties": {
            "slug": _SLUG,
            "title": {"type": "string"},
            "body": {"type": "string"},
            "cta_mode": _CTA,
            "cta_label": {"type": "string"},
            "lead_note": {
                "type": "string",
                "description": "Подсказка в форме заявки (cta_mode=lead)",
            },
            "is_active": {"type": "boolean"},
        },
        "required": ["slug", "title"],
    },
    scope=SCOPE_WRITE,
)
def create_modal_video_mcp(
    db: Session,
    _actor: McpActor,
    *,
    slug: str,
    title: str,
    body: str | None = None,
    cta_mode: str = "close",
    cta_label: str | None = None,
    lead_note: str | None = None,
    is_active: bool = True,
):
    body_req = AdminModalVideoCreateRequest(
        slug=slug,
        title=title,
        body=body,
        cta_mode=cta_mode if cta_mode in ("close", "lead") else "close",
        cta_label=cta_label,
        lead_note=lead_note,
        is_active=is_active,
    )
    return _run(db, admin_modal_videos.create_video, body=body_req)


@tool(
    "update_modal_video",
    "Изменить ролик (текст, slug, CTA, is_active). clear_video / clear_poster — удалить файлы.",
    {
        "type": "object",
        "properties": {
            "video_id": _UUID,
            "slug": _SLUG,
            "title": {"type": "string"},
            "body": {"type": "string"},
            "cta_mode": _CTA,
            "cta_label": {"type": "string"},
            "lead_note": {"type": "string"},
            "is_active": {"type": "boolean"},
            "clear_video": {"type": "boolean"},
            "clear_poster": {"type": "boolean"},
        },
        "required": ["video_id"],
    },
    scope=SCOPE_WRITE,
)
def update_modal_video_mcp(db: Session, _actor: McpActor, *, video_id: str, **fields):
    body = AdminModalVideoUpdateRequest.model_validate(fields)
    return _run(
        db,
        admin_modal_videos.update_video,
        video_id=_uuid(video_id, "video_id"),
        body=body,
    )


@tool(
    "upload_modal_video_file",
    "Загрузить видео (mov, mp4, webm…): base64 и filename. На сервере — mp4; при ffmpeg — постер из кадра.",
    {
        "type": "object",
        "properties": {
            "video_id": _UUID,
            "filename": {"type": "string", "description": "Например bijouterie.mov"},
            "content_base64": {"type": "string"},
        },
        "required": ["video_id", "filename", "content_base64"],
    },
    scope=SCOPE_WRITE,
)
def upload_modal_video_file_mcp(
    db: Session,
    _actor: McpActor,
    *,
    video_id: str,
    filename: str,
    content_base64: str,
):
    vid = _uuid(video_id, "video_id")
    row = db.get(ModalVideo, vid)
    if row is None:
        raise ToolArgumentError("Видео не найдено")
    _, data = _decode_video(content_base64, filename)
    try:
        video_url, poster_url = ingest_modal_video_bytes(vid, filename, data)
    except ValueError as exc:
        raise ToolArgumentError(str(exc)) from exc
    if row.video_url and row.video_url != video_url:
        delete_modal_video_file(row.video_url)
    row.video_url = video_url
    if poster_url:
        if row.poster_url and row.poster_url != poster_url:
            delete_modal_poster_file(row.poster_url)
        row.poster_url = poster_url
    db.commit()
    db.refresh(row)
    return _row_out(row)


@tool(
    "upload_modal_video_poster",
    "Загрузить постер (jpg, png, webp…) — base64. Перебивает автопостер из видео.",
    {
        "type": "object",
        "properties": {
            "video_id": _UUID,
            "filename": {"type": "string"},
            "content_base64": {"type": "string"},
        },
        "required": ["video_id", "filename", "content_base64"],
    },
    scope=SCOPE_WRITE,
)
def upload_modal_video_poster_mcp(
    db: Session,
    _actor: McpActor,
    *,
    video_id: str,
    filename: str,
    content_base64: str,
):
    vid = _uuid(video_id, "video_id")
    row = db.get(ModalVideo, vid)
    if row is None:
        raise ToolArgumentError("Видео не найдено")
    data = _decode_image_file(
        content_base64, filename, settings.hero_banner_max_file_bytes,
    )
    try:
        poster_url = ingest_modal_poster_bytes(vid, data)
    except ValueError as exc:
        raise ToolArgumentError(str(exc)) from exc
    if row.poster_url and row.poster_url != poster_url:
        delete_modal_poster_file(row.poster_url)
    row.poster_url = poster_url
    db.commit()
    db.refresh(row)
    return _row_out(row)