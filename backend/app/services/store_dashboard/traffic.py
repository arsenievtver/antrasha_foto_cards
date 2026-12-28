"""Трафик бутика со счётчика MegaCount через API Omega."""

from __future__ import annotations

from datetime import date, timedelta

import requests

from app.config import Settings

METRIC_INPUT = "100"
CHUNK_DAYS = 365
TIMEOUT_SEC = 20


def parse_traffic(body: list[dict]) -> dict[str, int]:
    """Дневные входы. Omega отдаёт -1 за дни без данных."""
    out: dict[str, int] = {}
    for obj in body:
        for point in obj.get("statistics") or []:
            value = (point.get("pc") or {}).get("input")
            day = str(point.get("date") or "")[:10]
            if day and value is not None and value >= 0:
                out[day] = int(value)
    return out


def load_traffic(settings: Settings, start: date, end: date) -> dict[str, int]:
    url = settings.omega_api_url.strip().rstrip("/")
    if not url.startswith("http"):
        url = f"https://{url}"
    headers = {"x-api-key": str(settings.omega_api_token).strip()}
    out: dict[str, int] = {}
    chunk_start = start
    while chunk_start <= end:
        chunk_end = min(end, chunk_start + timedelta(days=CHUNK_DAYS - 1))
        response = requests.post(
            f"{url}/api/v1/integration/statistics",
            headers=headers,
            json={
                "discreteness": "day",
                "timeZone": "+03:00",
                "period": {
                    "startDate": f"{chunk_start.isoformat()} 00:00",
                    "endDate": f"{chunk_end.isoformat()} 23:59",
                },
                "metrics": [METRIC_INPUT],
                "objects": [{"objectType": "level", "idType": "system", "id": settings.omega_level_id}],
            },
            timeout=TIMEOUT_SEC,
        )
        response.raise_for_status()
        out.update(parse_traffic(response.json()))
        chunk_start = chunk_end + timedelta(days=1)
    return out
