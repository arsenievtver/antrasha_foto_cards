"""Продажи поставок текущего сезона: оприходование, остаток тех же карточек и списания."""

from __future__ import annotations

import logging
import re
from collections import defaultdict
from datetime import date, timedelta

from app.services.weekly_insight.compute import season_bounds
from app.services.weekly_insight.fetch import MsFetcher, _moment, _nested_rows, _rub, href_id
from app.services.weekly_insight.parse import NON_ASSORTMENT_TOP_FOLDERS

log = logging.getLogger("app.store_dashboard.intakes")

_GENDER_RE = re.compile(r"\s*\((муж|жен)\)\s*$", re.I)
_PAREN_RE = re.compile(r"\([^)]*\)")
_ARTICLE_RE = re.compile(r"\b\d{4,}/\S+")
_SKIP_BRANDS = {"ТО"}
INTAKES_CALC = 2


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


def _stem(name: str | None) -> str:
    raw = name or ""
    color = ""
    found = re.search(r"\(([^)]*)\)", raw)
    if found:
        color = found.group(1).split(",")[0].strip().lower()
    text = _PAREN_RE.sub(" ", raw)
    text = _ARTICLE_RE.sub(" ", text)
    base = re.sub(r"\s+", " ", text).strip().lower()
    return f"{base}|{color}" if color else base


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


def _store_id(doc: dict) -> str | None:
    store = doc.get("store") if isinstance(doc.get("store"), dict) else {}
    return _key(store) or (str(doc.get("storeId") or "").strip().lower() or None)


def _intake_doc(doc: dict) -> dict | None:
    project = doc.get("project") if isinstance(doc.get("project"), dict) else {}
    brand = str(project.get("name") or "").strip()
    if _skip_brand(brand):
        return None
    lines = _lines(doc)
    if not lines:
        return None
    moment = str(doc.get("moment") or "")
    return {
        "id": doc.get("id"),
        "name": str(doc.get("name") or ""),
        "day": moment[:10],
        "moment": moment,
        "brand": brand or "Без марки",
        "store": _store_id(doc),
        "description": str(doc.get("description") or ""),
        "lines": lines,
    }


def collect_intake_docs(fetcher: MsFetcher, today: date) -> list[dict]:
    start, _code = season_bounds(today)
    rows = []
    for entity in ("enter", "supply"):
        for doc in _documents(fetcher, entity, start, today, "project,store,positions.assortment"):
            row = _intake_doc(doc)
            if row:
                rows.append(row)
    rows.sort(key=lambda r: (r["moment"], r["name"]))
    return rows


def collect_intakes(fetcher: MsFetcher, today: date) -> list[dict]:
    return collect_intake_docs(fetcher, today)


def collect_loss_docs(fetcher: MsFetcher, today: date) -> list[dict]:
    start, _code = season_bounds(today)
    rows = []
    for doc in _documents(fetcher, "loss", start, today, "store,positions.assortment"):
        lines = _lines(doc)
        if not lines:
            continue
        moment = str(doc.get("moment") or "")
        rows.append(
            {
                "id": doc.get("id"),
                "name": str(doc.get("name") or ""),
                "day": moment[:10],
                "moment": moment,
                "store": _store_id(doc),
                "lines": lines,
            }
        )
    rows.sort(key=lambda r: (r["moment"], r["name"]))
    return rows


def collect_losses(fetcher: MsFetcher, today: date) -> dict[str, float]:
    lost: dict[str, float] = defaultdict(float)
    for doc in collect_loss_docs(fetcher, today):
        for line in doc["lines"]:
            lost[line["key"]] += line["qty"]
    return dict(lost)


def collect_stock(fetcher: MsFetcher, on: date | None = None) -> dict[str, dict]:
    filt = "stockMode=positiveOnly"
    if on is not None:
        filt += f";moment={_moment(on, end=True)}"
    rows = fetcher.rows_all(
        "/report/stock/all",
        {"groupBy": "variant", "filter": filt},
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


def _qty_by_key(lines: list[dict]) -> dict[str, float]:
    out: dict[str, float] = defaultdict(float)
    for line in lines:
        out[line["key"]] += line["qty"]
    return dict(out)


def find_recards(intakes: list[dict], losses: list[dict]) -> list[dict]:
    """Списание и приход в тот же день: остаток переложили на новые карточки."""
    seen: set[str] = set()
    used_losses: set[str] = set()
    recards = []
    for enter in intakes:
        enter_keys = {line["key"] for line in enter["lines"]}
        fresh = not (enter_keys & seen)
        seen |= enter_keys
        if not fresh:
            continue
        stems = {_stem(line.get("name")) for line in enter["lines"]} - {""}
        opening_import = "начальн" in (enter.get("description") or "").lower()
        if not stems and not opening_import:
            continue
        match = None
        for loss in losses:
            if loss["id"] in used_losses or loss["day"] != enter["day"] or loss["moment"] > enter["moment"]:
                continue
            if enter.get("store") and loss.get("store") and enter["store"] != loss["store"]:
                continue
            loss_stems = {_stem(line.get("name")) for line in loss["lines"]} - {""}
            if (stems and (stems <= loss_stems or (opening_import and stems & loss_stems))) or (
                opening_import and not stems
            ):
                match = loss
        if match is None:
            continue
        used_losses.add(match["id"])
        recards.append({"enter": enter, "loss": match})
    return recards


def sell_through(
    intakes: list[dict],
    stock: dict[str, dict],
    losses: dict[str, float],
    today: date,
    opening: dict[str, dict] | None = None,
    recards: list[dict] | None = None,
) -> dict:
    """FIFO: сначала остаток на начало сезона, затем поставки. Перекладка на новые карточки не поставка."""
    start, code = season_bounds(today)
    opening = opening or {}
    recards = recards or []
    recard_enter_ids = {row["enter"]["id"] for row in recards}
    real_intakes = [doc for doc in intakes if doc["id"] not in recard_enter_ids]

    successors: dict[str, set[str]] = defaultdict(set)
    recard_loss_qty: dict[str, float] = defaultdict(float)
    recard_enter_qty = 0.0
    recard_lost_qty = 0.0
    for row in recards:
        gained_by_stem: dict[str, set[str]] = defaultdict(set)
        for line in row["enter"]["lines"]:
            gained_by_stem[_stem(line.get("name"))].add(line["key"])
        for line in row["loss"]["lines"]:
            successors[line["key"]] |= gained_by_stem.get(_stem(line.get("name"))) or set()
        for line in row["loss"]["lines"]:
            recard_loss_qty[line["key"]] += line["qty"]
            recard_lost_qty += line["qty"]
        recard_enter_qty += sum(line["qty"] for line in row["enter"]["lines"])
    unrecovered = max(0.0, recard_lost_qty - recard_enter_qty)

    def family(key: str) -> set[str]:
        seen = {key}
        stack = [key]
        while stack:
            cur = stack.pop()
            for nxt in successors.get(cur) or ():
                if nxt not in seen:
                    seen.add(nxt)
                    stack.append(nxt)
        return seen

    arrived: dict[str, list[dict]] = defaultdict(list)
    opening_lots: dict[str, dict] = {}
    tracked: set[str] = set()
    for doc in real_intakes:
        for i, line in enumerate(doc["lines"]):
            tracked.add(line["key"])
            arrived[line["key"]].append(
                {
                    "doc": doc,
                    "qty": line["qty"],
                    "cost": line["cost"],
                    "left_qty": 0.0,
                    "sold_qty": 0.0,
                    "written_qty": 0.0,
                    "order": (doc["day"], doc["name"], i),
                    "opening": False,
                }
            )
    for key in list(tracked):
        qty = float((opening.get(key) or {}).get("qty") or 0)
        if qty <= 0:
            continue
        opening_lots[key] = {
            "doc": None,
            "qty": qty,
            "cost": float((opening.get(key) or {}).get("cost") or 0),
            "left_qty": 0.0,
            "sold_qty": 0.0,
            "written_qty": 0.0,
            "order": ("", "", -1),
            "opening": True,
        }

    keys = set(arrived) | set(opening_lots)
    for key in keys:
        parts = ([opening_lots[key]] if key in opening_lots else []) + sorted(arrived[key], key=lambda p: p["order"])
        writeoff = max(0.0, float(losses.get(key) or 0) - float(recard_loss_qty.get(key) or 0))
        family_keys = family(key)
        on_hand = sum(float((stock.get(k) or {}).get("qty") or 0) for k in family_keys)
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
        arrived[key] = [part for part in parts if not part["opening"]]
        if key in opening_lots:
            opening_lots[key] = next(part for part in parts if part["opening"])

    if unrecovered:
        # Недостача при перекладке садится на старшие партии тех же карточек.
        left_loss = unrecovered
        pool = []
        for key in keys:
            if key in opening_lots:
                pool.append(opening_lots[key])
            pool.extend(arrived.get(key) or [])
        pool.sort(key=lambda p: p["order"])
        for part in pool:
            if left_loss <= 0:
                break
            take = min(part["left_qty"] + part["sold_qty"], left_loss)
            from_sold = min(part["sold_qty"], take)
            part["sold_qty"] -= from_sold
            part["left_qty"] -= take - from_sold
            part["written_qty"] += take
            left_loss -= take

    shipments: dict[str, dict] = {}
    for doc in real_intakes:
        shipments[doc["id"]] = {
            "id": doc["id"],
            "name": doc["name"],
            "day": doc["day"],
            "brand": display_brand(doc["brand"]),
            "arrived": 0.0,
            "opening": 0.0,
            "sold": 0.0,
            "written_off": 0.0,
            "left": 0.0,
            "left_cost": 0.0,
        }

    brands_open: dict[str, dict] = defaultdict(lambda: {"sold": 0.0, "written_off": 0.0, "left": 0.0, "left_cost": 0.0, "opening": 0.0})

    def add_part(target: dict, part: dict, key: str) -> None:
        family_keys = family(key)
        unit_cost = next((float((stock.get(k) or {}).get("cost") or 0) for k in family_keys if stock.get(k)), 0.0)
        target["sold"] += part["sold_qty"]
        target["written_off"] += part["written_qty"]
        target["left"] += part["left_qty"]
        target["left_cost"] += part["left_qty"] * (unit_cost or part["cost"])

    for key, parts in arrived.items():
        for part in parts:
            row = shipments[part["doc"]["id"]]
            row["arrived"] += part["qty"]
            add_part(row, part, key)
    for key, part in opening_lots.items():
        brand = None
        for doc in real_intakes:
            if any(line["key"] == key for line in doc["lines"]):
                brand = display_brand(doc["brand"])
                break
        if not brand:
            continue
        bucket = brands_open[brand]
        bucket["opening"] += part["qty"]
        add_part(bucket, part, key)

    brands: dict[str, dict] = {}
    for ship in shipments.values():
        brand = brands.setdefault(
            ship["brand"],
            {
                "brand": ship["brand"],
                "arrived": 0.0,
                "opening": 0.0,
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
    for name, extra in brands_open.items():
        brand = brands.get(name)
        if not brand:
            continue
        brand["opening"] += extra["opening"]
        brand["sold"] += extra["sold"]
        brand["written_off"] += extra["written_off"]
        brand["left"] += extra["left"]
        brand["left_cost"] += extra["left_cost"]

    def finish(row: dict, day: str) -> dict:
        arrived_n = row["arrived"]
        available = arrived_n + float(row.get("opening") or 0)
        days = (today - date.fromisoformat(day)).days
        sold = row["sold"]
        left = row["left"]
        pace = round(sold / days * 30, 1) if days > 0 and sold > 0 else None
        cover = round(left / (sold / days) / 7, 1) if days > 0 and sold > 0 and left > 0 else None
        return {
            **{k: row[k] for k in row if k != "shipments"},
            "arrived": _units(arrived_n),
            "opening": _units(row.get("opening") or 0),
            "available": _units(available),
            "sold": _units(sold),
            "written_off": _units(row["written_off"]),
            "left": _units(left),
            "left_cost": round(row["left_cost"], 0),
            "sold_pct": _pct(sold, available),
            "days": days,
            "pace_30": pace,
            "weeks_cover": cover,
            "slow": bool(days >= 45 and (_pct(sold, available) or 0) < 40),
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
    opening_n = sum(b["opening"] for b in brand_rows)
    available_n = arrived_n + opening_n
    sold_n = sum(b["sold"] for b in brand_rows)
    left_n = sum(b["left"] for b in brand_rows)
    written_n = sum(b["written_off"] for b in brand_rows)
    first_day = min((b["first_day"] for b in brand_rows), default=None)
    return {
        "season_from": start.isoformat(),
        "season_code": code,
        "as_of": today.isoformat(),
        "calc": INTAKES_CALC,
        "shipments": len(shipments),
        "arrived": _units(arrived_n) if brand_rows else 0,
        "opening": _units(opening_n) if brand_rows else 0,
        "available": _units(available_n) if brand_rows else 0,
        "sold": _units(sold_n) if brand_rows else 0,
        "written_off": _units(written_n) if brand_rows else 0,
        "left": _units(left_n) if brand_rows else 0,
        "left_cost": round(sum(b["left_cost"] for b in brand_rows), 0),
        "sold_pct": _pct(sold_n, available_n),
        "days": (today - date.fromisoformat(first_day)).days if first_day else None,
        "brands": brand_rows,
    }


def _aged(row: dict, today: date, day: str | None) -> dict:
    days = (today - date.fromisoformat(day)).days if day else row.get("days")
    sold = float(row.get("sold") or 0)
    left = float(row.get("left") or 0)
    available = float(row.get("available") or row.get("arrived") or 0)
    sold_pct = row.get("sold_pct")
    pace = round(sold / days * 30, 1) if days and sold > 0 else None
    cover = round(left / (sold / days) / 7, 1) if days and sold > 0 and left > 0 else None
    return {
        **row,
        "days": days,
        "pace_30": pace,
        "weeks_cover": cover,
        "slow": bool(days is not None and days >= 45 and (sold_pct or 0) < 40 and available),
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
    available = block.get("available")
    if available is None:
        available = block.get("arrived")
    sold_pct = block.get("sold_pct")
    if block.get("available") is None and available:
        sold_pct = _pct(float(block.get("sold") or 0), float(available))
    return {
        **block,
        "as_of": today.isoformat(),
        "days": max(first_days) if first_days else block.get("days"),
        "available": available,
        "sold_pct": sold_pct,
        "brands": brands,
    }


def load_season_intakes(fetcher: MsFetcher, today: date) -> dict:
    start, _code = season_bounds(today)
    intakes = collect_intake_docs(fetcher, today)
    losses = collect_loss_docs(fetcher, today)
    recards = find_recards(intakes, losses)
    skip_loss = {row["loss"]["id"] for row in recards}
    lost: dict[str, float] = defaultdict(float)
    for doc in losses:
        if doc["id"] in skip_loss:
            continue
        for line in doc["lines"]:
            lost[line["key"]] += line["qty"]
    opening = collect_stock(fetcher, start - timedelta(days=1))
    stock = collect_stock(fetcher)
    block = sell_through(intakes, stock, dict(lost), today, opening, recards)
    block["ready"] = True
    log.info(
        "store_dashboard: поставки сезона %s, марок %s, продано %s из %s",
        block["shipments"],
        len(block["brands"]),
        block["sold"],
        block.get("available") or block["arrived"],
    )
    return block
