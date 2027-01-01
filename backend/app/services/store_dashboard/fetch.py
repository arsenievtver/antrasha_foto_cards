"""Выгрузка чеков, возвратов, отгрузок, прибыли и остатков для дашборда магазина."""

from __future__ import annotations

from datetime import date

from app.services.store_dashboard.compute import profit_totals
from app.services.warehouse_analytics.constants import (
    RETAILSTORE_ANTRASHA_ID,
    STORE_ANTRASHA_ID,
    STORE_STOCK_ID,
)
from app.services.weekly_insight.fetch import MsFetcher, _moment, _nested_rows, _rub, href_id
from app.services.weekly_insight.parse import CERTIFICATE_TOP_FOLDERS

PLACEHOLDER_NAMES = {"отказался", "покупатель", "розничный покупатель"}


def _is_certificate(assortment: dict) -> bool:
    path = str(assortment.get("pathName") or assortment.get("pathname") or "")
    name = str(assortment.get("name") or "").lower()
    top = path.split("/")[0] if path else ""
    if top in CERTIFICATE_TOP_FOLDERS:
        return True
    return "сертификат" in name


def _agent(doc: dict) -> tuple[str | None, str]:
    agent = doc.get("agent") if isinstance(doc.get("agent"), dict) else {}
    aid = str(agent.get("id") or "").lower() or None
    name = str(agent.get("name") or "").strip()
    return aid, name


def _named(aid: str | None, name: str) -> bool:
    return bool(aid) and name.lower() not in PLACEHOLDER_NAMES


def _retail_docs(fetcher: MsFetcher, entity: str, date_from: date, date_to: date) -> list[dict]:
    store = fetcher.client.href("retailstore", RETAILSTORE_ANTRASHA_ID)
    docs = fetcher.rows_all(
        f"/entity/{entity}",
        {
            "filter": (
                f"moment>={_moment(date_from)};moment<={_moment(date_to, end=True)};retailStore={store}"
            ),
            "expand": "positions.assortment,agent",
            "order": "moment,asc",
        },
        page=100,
    )
    out = []
    for d in docs:
        if not d.get("applicable", True):
            continue
        rows, size = _nested_rows(d.get("positions"))
        if size > len(rows):
            rows = fetcher.rows_all(
                f"/entity/{entity}/{d['id']}/positions",
                {"expand": "assortment"},
                page=1000,
            )
        d["_positions"] = rows
        out.append(d)
    return out


def _line_from_pos(pos: dict) -> dict | None:
    ass = pos.get("assortment") if isinstance(pos.get("assortment"), dict) else {}
    qty = float(pos.get("quantity") or 0)
    price = _rub(pos.get("price"))
    disc = float(pos.get("discount") or 0)
    return {
        "qty": qty,
        "list_price": price,
        "discount_pct": disc,
        "sum": round(qty * price * (1 - disc / 100), 2),
        "product_id": href_id(ass)[1],
        "certificate": _is_certificate(ass),
    }


def _goods(lines: list[dict]) -> list[dict]:
    return [ln for ln in lines if not ln["certificate"]]


def _sale_doc(doc: dict) -> dict | None:
    """Чек целиком: сертификат — тоже продажа, деньги за него приходят в этот день.

    Погашение потом проходит скидкой на вещи, часто до нуля. Если сертификат
    выкинуть, эта выручка не попадёт ни в день продажи, ни в день погашения.
    Вещи, уценка и цена вещи считаются только по товарам.
    """
    aid, name = _agent(doc)
    lines = [ln for pos in doc.get("_positions") or [] if (ln := _line_from_pos(pos))]
    if not lines:
        return None
    goods = _goods(lines)
    moment = str(doc.get("moment") or "")
    hour = int(moment[11:13]) if len(moment) >= 13 and moment[11:13].isdigit() else None
    return {
        "id": doc.get("id"),
        "day": moment[:10],
        "hour": hour,
        "agent_id": aid if _named(aid, name) else None,
        "sum": round(sum(l["sum"] for l in lines), 2),
        "goods_sum": round(sum(l["sum"] for l in goods), 2),
        "listed": round(sum(l["qty"] * l["list_price"] for l in lines), 2),
        "units": sum(l["qty"] for l in goods),
        "markdown_units": sum(l["qty"] for l in goods if l["discount_pct"] > 20),
    }


def collect_sales(fetcher: MsFetcher, date_from: date, date_to: date) -> list[dict]:
    sales = []
    for doc in _retail_docs(fetcher, "retaildemand", date_from, date_to):
        if sale := _sale_doc(doc):
            sale["retail"] = True
            sales.append(sale)
    return sales


def collect_returns(fetcher: MsFetcher, date_from: date, date_to: date) -> list[dict]:
    returns = []
    for doc in _retail_docs(fetcher, "retailsalesreturn", date_from, date_to):
        lines = [ln for pos in doc.get("_positions") or [] if (ln := _line_from_pos(pos))]
        if not lines:
            continue
        goods = _goods(lines)
        returns.append(
            {
                "id": doc.get("id"),
                "day": str(doc.get("moment") or "")[:10],
                "sum": round(sum(l["sum"] for l in lines), 2),
                "goods_sum": round(sum(l["sum"] for l in goods), 2),
                "units": sum(l["qty"] for l in goods),
            }
        )
    return returns


def collect_retail(fetcher: MsFetcher, date_from: date, date_to: date) -> tuple[list[dict], list[dict]]:
    return collect_sales(fetcher, date_from, date_to), collect_returns(fetcher, date_from, date_to)


def collect_demands(fetcher: MsFetcher, date_from: date, date_to: date) -> list[dict]:
    """Отгрузки со склада бутика: та же продажа, только оплата от компании."""
    store = fetcher.client.href("store", STORE_ANTRASHA_ID)
    docs = fetcher.rows_all(
        "/entity/demand",
        {
            "filter": f"moment>={_moment(date_from)};moment<={_moment(date_to, end=True)};store={store};applicable=true",
            "expand": "positions.assortment,agent",
            "order": "moment,asc",
        },
        page=100,
    )
    out = []
    for doc in docs:
        rows, size = _nested_rows(doc.get("positions"))
        if size > len(rows):
            rows = fetcher.rows_all(f"/entity/demand/{doc['id']}/positions", {"expand": "assortment"}, page=100)
        doc["_positions"] = rows
        if sale := _sale_doc(doc):
            out.append(sale)
    return out


def oldest_edited_demand(fetcher: MsFetcher, since: date, floor: date) -> date | None:
    """Самая ранняя дата отгрузки, изменённой начиная с since."""
    store = fetcher.client.href("store", STORE_ANTRASHA_ID)
    docs = fetcher.rows_all(
        "/entity/demand",
        {"filter": f"updated>={_moment(since)};moment>={_moment(floor)};store={store}"},
    )
    days = [str(d.get("moment") or "")[:10] for d in docs if d.get("moment")]
    return date.fromisoformat(min(days)) if days else None


def stock_cost(fetcher: MsFetcher, *, store_id: str | None = None, on: date | None = None) -> dict:
    params: dict = {"groupBy": "product", "filter": "stockMode=positiveOnly"}
    if store_id:
        params["filter"] += f";store={fetcher.client.href('store', store_id)}"
    if on:
        params["filter"] += f";moment={_moment(on, end=True)}"
    rows = fetcher.rows_all("/report/stock/all", params)
    cost = 0.0
    units = 0.0
    for r in rows:
        qty = float(r.get("stock") or 0)
        units += qty
        cost += qty * _rub(r.get("price"))
    return {"cost": round(cost, 2), "units": round(units, 1)}


def profit_window(fetcher: MsFetcher, date_from: date, date_to: date, store_id: str | None = None) -> dict:
    params = {"momentFrom": _moment(date_from), "momentTo": _moment(date_to, end=True)}
    if store_id:
        params["filter"] = f"store={fetcher.client.href('store', store_id)}"
    rows = fetcher.rows_all("/report/profit/byemployee", params)
    sell = sum(_rub(r.get("sellSum")) for r in rows)
    ret = sum(_rub(r.get("returnSum")) for r in rows)
    cogs = sum(_rub(r.get("sellCostSum")) - _rub(r.get("returnCostSum")) for r in rows)
    return profit_totals(sell - ret, cogs)


def load_stock(fetcher: MsFetcher, today: date, previous: dict | None = None) -> dict:
    month_start = date(today.year, today.month, 1)
    month_start_ly = date(today.year - 1, today.month, 1)
    previous = previous or {}
    if previous.get("month_start_day") == month_start.isoformat():
        fixed = {k: previous.get(k) for k in ("month_start", "month_start_ly", "month_start_day", "month_start_ly_day")}
    else:
        fixed = {
            "month_start": stock_cost(fetcher, on=month_start),
            "month_start_ly": stock_cost(fetcher, on=month_start_ly),
            "month_start_day": month_start.isoformat(),
            "month_start_ly_day": month_start_ly.isoformat(),
        }
    return {
        "boutique_now": stock_cost(fetcher, store_id=STORE_ANTRASHA_ID),
        "stock_now": stock_cost(fetcher, store_id=STORE_STOCK_ID),
        **fixed,
    }
