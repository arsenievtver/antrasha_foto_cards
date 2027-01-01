"""Трафик бутика со счётчика MegaCount через API Omega."""

from __future__ import annotations

from datetime import date, timedelta

import requests

from app.config import Settings

METRIC_INPUT = "100"
METRIC_MEN = "500"
METRIC_WOMEN = "501"
METRIC_STAY = "502"
CHUNK_DAYS = 365
HOUR_CHUNK_DAYS = 7
TIMEOUT_SEC = 20


def _points(body: list[dict]):
    for obj in body:
        yield from obj.get("statistics") or []


def parse_traffic(body: list[dict]) -> dict[str, int]:
    """Дневные входы. Omega отдаёт -1 за дни без данных."""
    out: dict[str, int] = {}
    for point in _points(body):
        value = (point.get("pc") or {}).get("input")
        day = str(point.get("date") or "")[:10]
        if day and value is not None and value >= 0:
            out[day] = int(value)
    return out


def parse_profile(body: list[dict]) -> dict[str, dict]:
    """Пол и среднее время в бутике. Время Omega отдаёт в секундах."""
    out: dict[str, dict] = {}
    for point in _points(body):
        day = str(point.get("date") or "")[:10]
        ai = point.get("ai") or {}
        men = ai.get("menPercent")
        women = ai.get("womenPercent")
        stay = ai.get("menAndWomenAverageStayTime")
        row: dict[str, float] = {}
        if men is not None and men >= 0:
            row["men"] = float(men)
        if women is not None and women >= 0:
            row["women"] = float(women)
        if stay is not None and stay >= 0:
            row["stay"] = float(stay)
        if day and row:
            out[day] = row
    return out


def parse_hours(body: list[dict]) -> dict[str, list[int]]:
    """Входы по часам. День без единого значения не сохраняется."""
    out: dict[str, list[int]] = {}
    for point in _points(body):
        stamp = str(point.get("date") or "")
        value = (point.get("pc") or {}).get("input")
        if len(stamp) < 13 or value is None or value < 0:
            continue
        day = stamp[:10]
        hour = int(stamp[11:13])
        if not 0 <= hour <= 23:
            continue
        row = out.setdefault(day, [0] * 24)
        row[hour] = int(value)
    return out


def _base_url(settings: Settings) -> str:
    url = settings.omega_api_url.strip().rstrip("/")
    return url if url.startswith("http") else f"https://{url}"


def _post(
    settings: Settings,
    discreteness: str,
    start: date,
    end: date,
    metrics: list[str],
    timeout: float = TIMEOUT_SEC,
) -> list[dict]:
    response = requests.post(
        f"{_base_url(settings)}/api/v1/integration/statistics",
        headers={"x-api-key": str(settings.omega_api_token).strip()},
        json={
            "discreteness": discreteness,
            "timeZone": "+03:00",
            "period": {
                "startDate": f"{start.isoformat()} 00:00",
                "endDate": f"{end.isoformat()} 23:59",
            },
            "metrics": metrics,
            "objects": [{"objectType": "level", "idType": "system", "id": settings.omega_level_id}],
        },
        timeout=timeout,
    )
    response.raise_for_status()
    return response.json()


def _chunks(start: date, end: date, size: int):
    chunk_start = start
    while chunk_start <= end:
        chunk_end = min(end, chunk_start + timedelta(days=size - 1))
        yield chunk_start, chunk_end
        chunk_start = chunk_end + timedelta(days=1)


def load_traffic(settings: Settings, start: date, end: date, timeout: float = TIMEOUT_SEC) -> dict[str, int]:
    out: dict[str, int] = {}
    for a, b in _chunks(start, end, CHUNK_DAYS):
        out.update(parse_traffic(_post(settings, "day", a, b, [METRIC_INPUT], timeout=timeout)))
    return out


def load_profile(settings: Settings, start: date, end: date, timeout: float = TIMEOUT_SEC) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for a, b in _chunks(start, end, CHUNK_DAYS):
        out.update(parse_profile(_post(settings, "day", a, b, [METRIC_MEN, METRIC_WOMEN, METRIC_STAY], timeout=timeout)))
    return out


def load_hours(settings: Settings, start: date, end: date, timeout: float = TIMEOUT_SEC) -> dict[str, list[int]]:
    """Почасовой трафик. Omega отдаёт час не больше чем за 7 дней."""
    out: dict[str, list[int]] = {}
    for a, b in _chunks(start, end, HOUR_CHUNK_DAYS):
        out.update(parse_hours(_post(settings, "hour", a, b, [METRIC_INPUT], timeout=timeout)))
    return out
