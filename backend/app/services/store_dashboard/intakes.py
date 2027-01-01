"""Продажи поставок текущего сезона: оприходование, остаток тех же карточек и списания."""

from __future__ import annotations

import logging
import re
from collections import defaultdict
from datetime import date

from app.services.weekly_insight.compute import season_bounds
from app.services.weekly_insight.fetch import MsFetcher, _moment, _nested_rows, _rub, href_id
from app.services.weekly_insight.parse import NON_ASSORTMENT_TOP_FOLDERS

log = logging.getLogger("app.store_dashboard.intakes")

_GENDER_RE = re.compile(r"\s*\((муж|жен)\)\s*$", re.I)
_SKIP_BRANDS = {"ТО"}


def display_brand(name: str | None) -> str:
    text = (name or "").strip() or "Без марки"
    return _GENDER_RE.sub(r" \1", text).strip() or "Без марки"


def _skip_brand(name: str | None) -> bool:
    return (name or "").strip().upper() in _SKIP_BRANDS


def _key(obj: dict | None) -> str | None:
    if not isinstance(obj, dict):
        return None
    _kind, vid = href_id(obj)
    if vid:
        return vid
    own = str(obj.get("id") or "").strip().lower()
    return own or None


def _skip_assortment(ass: dict) -> bool:
    path = str(ass.get("pathName") or ass.get("pathname") or "")
    name = str(ass.get("name") or "").lower()
    top = path.split("/")[0] if path else ""
    if top in NON_ASSORTMENT_TOP_FOLDERS:
        return True
    return "сертификат" in name


def _units(value: float) -> int | float:
    return int(value) if float(value).is_integer() else round(value, 1)


def _pct(part: float, whole: float) -> float | None:
    return round(part / whole * 100, 1) if whole else None


def _documents(fetcher: MsFetcher, entity: str, date_from: date, date_to: date, expand: str) -> list[dict]:
    docs = fetcher.rows_all(
        f"/entity/{entity}",
        {
            "filter": (
                f"moment>={_moment(date_from)};moment<={_moment(date_to, end=True)};applicable=true"
            ),
            "expand": expand,
            "order": "moment,asc",
        },
        page=100,
    )
    out = []
    for doc in docs:
        if not doc.get("applicable", True):
            continue
        rows, size = _nested_rows(doc.get("positions"))
        if size > len(rows):
            rows = fetcher.rows_all(
                f"/entity/{entity}/{doc['id']}/positions",
                {"expand": "assortment"},
                page=1000,
            )
        doc["_positions"] = rows
        out.append(doc)
    return out


def _lines(doc: dict) -> list[dict]:
    lines = []
    for pos in doc.get("_positions") or []:
        ass = pos.get("assortment") if isinstance(pos.get("assortment"), dict) else {}
        if _skip_assortment(ass):
            continue
        key = _key(ass)
        qty = float(pos.get("quantity") or 0)
        if not key or qty <= 0:
            continue
        lines.append({"key": key, "qty": qty, "cost": _rub(pos.get("price")), "name": ass.get("name")})
    return lines


def collect_intakes(fetcher: MsFetcher, today: date) -> list[dict]:
    start, _code = season_bounds(today)
    rows = []
    for entity in ("enter", "supply"):
        for doc in _documents(fetcher, entity, start, today, "project,positions.assortment"):
            project = doc.get("project") if isinstance(doc.get("project"), dict) else {}
            brand = str(project.get("name") or "").strip()
            if _skip_brand(brand):
                continue
            lines = _lines(doc)
            if not lines:
                continue
            rows.append(
                {
                    "id": doc.get("id"),
                    "name": str(doc.get("name") or ""),
                    "day": str(doc.get("moment") or "")[:10],
                    "brand": brand or "Без марки",
                    "lines": lines,
                }
            )
    rows.sort(key=lambda r: (r["day"], r["name"]))
    return rows


def collect_losses(fetcher: MsFetcher, today: date) -> dict[str, float]:
    start, _code = season_bounds(today)
    lost: dict[str, float] = defaultdict(float)
    for doc in _documents(fetcher, "loss", start, today, "positions.assortment"):
        for line in _lines(doc):
            lost[line["key"]] += line["qty"]
    return dict(lost)


def collect_stock(fetcher: MsFetcher) -> dict[str, dict]:
    rows = fetcher.rows_all(
        "/report/stock/all",
        {"groupBy": "variant", "filter": "stockMode=positiveOnly"},
    )
    out: dict[str, dict] = {}
    for row in rows:
        key = _key(row)
        if not key:
            continue
        qty = float(row.get("stock") or 0)
        if qty <= 0:
            continue
        prev = out.get(key)
        if prev:
            prev["qty"] += qty
        else:
            out[key] = {"qty": qty, "cost": _rub(row.get("price"))}
    return out


def sell_through(intakes: list[dict], stock: dict[str, dict], losses: dict[str, float], today: date) -> dict:
    """FIFO: старая поставка продаётся и списывается первой, свежая держит остаток."""
    start, code = season_bounds(today)
    arrived: dict[str, list[dict]] = defaultdict(list)
    for doc in intakes:
        for i, line in enumerate(doc["lines"]):
            arrived[line["key"]].append(
                {
                    "doc": doc,
                    "qty": line["qty"],
                    "cost": line["cost"],
                    "left_qty": 0.0,
                    "sold_qty": 0.0,
                    "written_qty": 0.0,
                    "order": (doc["day"], doc["name"], i),
                }
            )

    for key, parts in arrived.items():
        parts.sort(key=lambda p: p["order"])
        writeoff = float(losses.get(key) or 0)
        on_hand = float((stock.get(key) or {}).get("qty") or 0)
        unit_cost = float((stock.get(key) or {}).get("cost") or 0)
        for part in parts:
            take = min(part["qty"], writeoff)
            part["written_qty"] = take
            writeoff -= take
            part["sold_qty"] = part["qty"] - take
        remain = on_hand
        for part in reversed(parts):
            keep = min(part["sold_qty"], remain)
            part["left_qty"] = keep
            part["sold_qty"] -= keep
            remain -= keep

    shipments: dict[str, dict] = {}
    for doc in intakes:
        shipments[doc["id"]] = {
            "id": doc["id"],
            "name": doc["name"],
            "day": doc["day"],
            "brand": display_brand(doc["brand"]),
            "arrived": 0.0,
            "sold": 0.0,
            "written_off": 0.0,
            "left": 0.0,
            "left_cost": 0.0,
        }

    for key, parts in arrived.items():
        unit_cost = float((stock.get(key) or {}).get("cost") or 0)
        for part in parts:
            row = shipments[part["doc"]["id"]]
            row["arrived"] += part["qty"]
            row["sold"] += part["sold_qty"]
            row["written_off"] += part["written_qty"]
            row["left"] += part["left_qty"]
            row["left_cost"] += part["left_qty"] * (unit_cost or part["cost"])

    brands: dict[str, dict] = {}
    for ship in shipments.values():
        brand = brands.setdefault(
            ship["brand"],
            {
                "brand": ship["brand"],
                "arrived": 0.0,
                "sold": 0.0,
                "written_off": 0.0,
                "left": 0.0,
                "left_cost": 0.0,
                "first_day": ship["day"],
                "last_day": ship["day"],
                "shipments": [],
            },
        )
        for field in ("arrived", "sold", "written_off", "left", "left_cost"):
            brand[field] += ship[field]
        brand["first_day"] = min(brand["first_day"], ship["day"])
        brand["last_day"] = max(brand["last_day"], ship["day"])
        brand["shipments"].append(ship)

    def finish(row: dict, day: str) -> dict:
        arrived_n = row["arrived"]
        days = (today - date.fromisoformat(day)).days
        sold = row["sold"]
        left = row["left"]
        pace = round(sold / days * 30, 1) if days > 0 and sold > 0 else None
        cover = round(left / (sold / days) / 7, 1) if days > 0 and sold > 0 and left > 0 else None
        return {
            **{k: row[k] for k in row if k != "shipments"},
            "arrived": _units(arrived_n),
            "sold": _units(sold),
            "written_off": _units(row["written_off"]),
            "left": _units(left),
            "left_cost": round(row["left_cost"], 0),
            "sold_pct": _pct(sold, arrived_n),
            "days": days,
            "pace_30": pace,
            "weeks_cover": cover,
            "slow": bool(days >= 45 and (_pct(sold, arrived_n) or 0) < 40),
        }

    brand_rows = []
    for brand in brands.values():
        ships = [finish(s, s["day"]) for s in sorted(brand["shipments"], key=lambda s: s["day"])]
        row = finish(brand, brand["first_day"])
        row["last_days"] = (today - date.fromisoformat(brand["last_day"])).days
        row["shipments"] = ships
        brand_rows.append(row)
    brand_rows.sort(key=lambda r: (r["sold_pct"] is None, r["sold_pct"] if r["sold_pct"] is not None else 0, -r["days"]))

    arrived_n = sum(b["arrived"] for b in brand_rows)
    sold_n = sum(b["sold"] for b in brand_rows)
    left_n = sum(b["left"] for b in brand_rows)
    written_n = sum(b["written_off"] for b in brand_rows)
    first_day = min((b["first_day"] for b in brand_rows), default=None)
    return {
        "season_from": start.isoformat(),
        "season_code": code,
        "as_of": today.isoformat(),
        "shipments": len(shipments),
        "arrived": _units(arrived_n) if brand_rows else 0,
        "sold": _units(sold_n) if brand_rows else 0,
        "written_off": _units(written_n) if brand_rows else 0,
        "left": _units(left_n) if brand_rows else 0,
        "left_cost": round(sum(b["left_cost"] for b in brand_rows), 0),
        "sold_pct": _pct(sold_n, arrived_n),
        "days": (today - date.fromisoformat(first_day)).days if first_day else None,
        "brands": brand_rows,
    }


def _aged(row: dict, today: date, day: str | None) -> dict:
    days = (today - date.fromisoformat(day)).days if day else row.get("days")
    sold = float(row.get("sold") or 0)
    left = float(row.get("left") or 0)
    arrived = float(row.get("arrived") or 0)
    sold_pct = row.get("sold_pct")
    pace = round(sold / days * 30, 1) if days and sold > 0 else None
    cover = round(left / (sold / days) / 7, 1) if days and sold > 0 and left > 0 else None
    return {
        **row,
        "days": days,
        "pace_30": pace,
        "weeks_cover": cover,
        "slow": bool(days is not None and days >= 45 and (sold_pct or 0) < 40 and arrived),
    }


def render_intakes(block: dict | None, today: date) -> dict | None:
    if not block:
        return None
    brands = []
    for brand in block.get("brands") or []:
        ships = [_aged(ship, today, ship.get("day")) for ship in brand.get("shipments") or []]
        row = _aged(brand, today, brand.get("first_day"))
        last = brand.get("last_day")
        row["last_days"] = (today - date.fromisoformat(last)).days if last else brand.get("last_days")
        row["shipments"] = ships
        brands.append(row)
    first_days = [b["days"] for b in brands if b.get("days") is not None]
    return {**block, "as_of": today.isoformat(), "days": max(first_days) if first_days else block.get("days"), "brands": brands}


def load_season_intakes(fetcher: MsFetcher, today: date) -> dict:
    intakes = collect_intakes(fetcher, today)
    losses = collect_losses(fetcher, today)
    stock = collect_stock(fetcher)
    block = sell_through(intakes, stock, losses, today)
    block["ready"] = True
    log.info(
        "store_dashboard: поставки сезона %s, марок %s, продано %s из %s",
        block["shipments"],
        len(block["brands"]),
        block["sold"],
        block["arrived"],
    )
    return block
