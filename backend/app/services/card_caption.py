"""Подпись кадра в ленте: виды вещей, без артикула и без марки."""

from __future__ import annotations

import re
from collections.abc import Sequence

_SPACE = re.compile(r"\s+")
_EDGE = re.compile(r"^[\s,;./\-–—]+|[\s,;./\-–—]+$")
_MAX_LEN = 160


def garment_label(
    name: str | None,
    *,
    article: str | None = None,
    brands: Sequence[str] | None = None,
) -> str | None:
    text = (name or "").strip()
    if not text:
        return None
    art = (article or "").strip()
    if len(art) >= 2:
        text = re.sub(re.escape(art), " ", text, flags=re.IGNORECASE)
    for brand in brands or ():
        raw = (brand or "").strip()
        if len(raw) < 2:
            continue
        text = re.sub(rf"\b{re.escape(raw)}\b", " ", text, flags=re.IGNORECASE)
    text = _EDGE.sub("", _SPACE.sub(" ", text)).strip()
    if not text:
        return None
    return text[:1].upper() + text[1:]


def frame_caption(labels: Sequence[str]) -> str | None:
    seen: set[str] = set()
    parts: list[str] = []
    for label in labels:
        cleaned = (label or "").strip()
        if not cleaned:
            continue
        key = cleaned.casefold()
        if key in seen:
            continue
        seen.add(key)
        parts.append(cleaned)
    if not parts:
        return None
    if len(parts) == 1:
        return parts[0][:_MAX_LEN]
    head = parts[0]
    tail = [part[:1].lower() + part[1:] for part in parts[1:]]
    if len(tail) == 1:
        text = f"{head} и {tail[0]}"
    else:
        text = ", ".join([head, *tail[:-1]]) + " и " + tail[-1]
    return text[:_MAX_LEN]


def caption_from_products(
    *,
    name: str | None,
    article: str | None = None,
    brands: Sequence[str] | None = None,
    linked: Sequence[dict] | None = None,
) -> str | None:
    labels: list[str] = []
    primary = garment_label(name, article=article, brands=brands)
    if primary:
        labels.append(primary)
    for item in linked or ():
        if not isinstance(item, dict):
            continue
        label = garment_label(
            str(item.get("name") or ""),
            article=str(item.get("article") or "") or None,
            brands=brands,
        )
        if label:
            labels.append(label)
    return frame_caption(labels)


def caption_for_job(job) -> str | None:
    """Подпись по снимку задачи: первая вещь, затем привязанные, в порядке сканирования."""
    brands: list[str] = []
    brand = getattr(job, "brand", None)
    brand_name = getattr(brand, "name", None) if brand is not None else None
    if brand_name:
        brands.append(str(brand_name))
    supplier = getattr(job, "supplier_name", None)
    if supplier:
        brands.append(str(supplier))
    return caption_from_products(
        name=getattr(job, "product_name", None),
        article=getattr(job, "article", None),
        brands=brands,
        linked=getattr(job, "linked_products", None),
    )
