"""
Уменьшенные копии для сетки коллекции: grid/<путь>.webp в тех же бакетах.

Оригинал не трогает. Уже готовые копии пропускает.

Запуск из каталога backend:
  PYTHONPATH=. .venv/bin/python scripts/build_grid_photos.py
"""
from __future__ import annotations

import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from botocore.exceptions import ClientError

from app.config import settings
from app.services.image_prepare import grid_webp_bytes
from app.services.yc_storage import (
    get_s3_client,
    grid_key_for,
    is_image_key,
    public_object_url,
    put_image_object,
    read_object_bytes,
)


def _exists(client, bucket: str, key: str) -> bool:
    try:
        client.head_object(Bucket=bucket, Key=key)
        return True
    except ClientError:
        return False


def _keys(client, bucket: str) -> list[str]:
    keys: list[str] = []
    paginator = client.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=bucket):
        for obj in page.get("Contents") or []:
            key = obj.get("Key") or ""
            if is_image_key(key):
                keys.append(key)
    return keys


def _one(client, bucket: str, key: str) -> tuple[str, str, int, int]:
    grid_key = grid_key_for(key)
    try:
        if _exists(client, bucket, grid_key):
            return "skip", key, 0, 0
        raw = read_object_bytes(bucket, key)
        small = grid_webp_bytes(raw)
        put_image_object(bucket, grid_key, small, content_type="image/webp")
    except Exception as exc:
        raise RuntimeError(f"{bucket}/{key}: {type(exc).__name__}: {exc}") from exc
    return "ok", public_object_url(bucket, grid_key), len(raw), len(small)


def main() -> None:
    client = get_s3_client()
    buckets = [settings.yc_bucket_men, settings.yc_bucket_women]
    jobs: list[tuple[str, str]] = []
    for bucket in buckets:
        keys = _keys(client, bucket)
        print(f"{bucket}: {len(keys)} originals", flush=True)
        jobs.extend((bucket, key) for key in keys)
    made = 0
    skipped = 0
    failed = 0
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(_one, client, bucket, key) for bucket, key in jobs]
        for done, future in enumerate(as_completed(futures), start=1):
            try:
                status, name, raw_n, small_n = future.result()
            except Exception as exc:
                failed += 1
                print(f"  FAIL {type(exc).__name__}: {exc}", flush=True)
                continue
            if status == "skip":
                skipped += 1
                continue
            made += 1
            print(
                f"  {done}/{len(jobs)} {raw_n // 1024}KB → {small_n // 1024}KB {name}",
                flush=True,
            )
    print(f"done made={made} skipped={skipped} failed={failed}", flush=True)


if __name__ == "__main__":
    main()
