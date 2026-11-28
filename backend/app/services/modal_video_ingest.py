"""Сохранение ролика и постера modal video (админка и MCP)."""

from __future__ import annotations

import logging
import tempfile
import uuid
from pathlib import Path

from app.config import settings
from app.services.modal_video_storage import (
    poster_file_path,
    poster_url_for,
    video_file_path,
    video_url_for,
)
from app.services.video_transcode import extract_poster, ffmpeg_available, transcode_to_mp4

log = logging.getLogger("app.modal_video_ingest")

_ALLOWED_VIDEO_EXT = {".mp4", ".mov", ".webm", ".m4v", ".qt"}


def normalize_video_ext(filename: str) -> str:
    ext = Path(filename or "").suffix.lower()
    if ext == ".quicktime":
        return ".mov"
    return ext


def ingest_modal_video_bytes(
    video_id: uuid.UUID,
    filename: str,
    data: bytes,
) -> tuple[str, str | None]:
    """Пишет mp4 на диск, по возможности постер из кадра. Возвращает video_url, poster_url."""
    if not data:
        raise ValueError("Пустой файл")
    max_bytes = settings.modal_video_max_file_bytes
    if len(data) > max_bytes:
        raise ValueError(f"Файл больше {max_bytes // (1024 * 1024)} МБ")

    ext = normalize_video_ext(filename)
    if ext not in _ALLOWED_VIDEO_EXT:
        raise ValueError(
            f"Допустимые форматы: {', '.join(sorted(_ALLOWED_VIDEO_EXT))}"
        )

    dest = video_file_path(video_id)
    dest.parent.mkdir(parents=True, exist_ok=True)
    poster_dest = poster_file_path(video_id)

    with tempfile.TemporaryDirectory(prefix="antrasha-video-") as tmp:
        src = Path(tmp) / f"src{ext}"
        src.write_bytes(data)
        out = Path(tmp) / "out.mp4"
        if ffmpeg_available():
            transcode_to_mp4(src, out)
        else:
            log.warning("ffmpeg не найден — сохраняем исходник без сжатия")
            out.write_bytes(src.read_bytes())
        dest.write_bytes(out.read_bytes())
        if ffmpeg_available():
            try:
                extract_poster(dest, poster_dest)
            except Exception:
                log.exception("poster extract failed")

    poster_url = poster_url_for(video_id) if poster_dest.is_file() else None
    return video_url_for(video_id), poster_url


def ingest_modal_poster_bytes(video_id: uuid.UUID, data: bytes) -> str:
    if not data:
        raise ValueError("Пустой файл")
    if len(data) > settings.hero_banner_max_file_bytes:
        raise ValueError("Постер больше 8 МБ")
    dest = poster_file_path(video_id)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    return poster_url_for(video_id)