"""Выгрузка чеков, возвратов, отгрузок, прибыли и остатков для дашборда магазина."""

from __future__ import annotations

import logging
from datetime import date

from app.services.warehouse_analytics.constants import (
    RETAILSTORE_ANTRASHA_ID,
    STORE_ANTRASHA_ID,
    STORE_STOCK_ID,
)
from app.services.warehouse_analytics.ms_client import MoySkladAnalyticsClient
from app.services.weekly_insight.fetch import HTTP_TIMEOUT_SEC, MsFetcher, _moment, _nested_rows, _rub, href_id
from app.services.weekly_insight.parse import CERTIFICATE_TOP_FOLDERS

log = logging.getLogger("app.store_dashboard.fetch")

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
    if _is_certificate(ass):
        return None
    qty = float(pos.get("quantity") or 0)
    price = _rub(pos.get("price"))
    disc = float(pos.get("discount") or 0)
    return {
        "qty": qty,
        "list_price": price,
        "discount_pct": disc,
        "sum": round(qty * price * (1 - disc / 100), 2),
        "product_id": href_id(ass)[1],
    }


def collect_retail(fetcher: MsFetcher, date_from: date, date_to: date) -> tuple[list[dict], list[dict]]:
    sales = []
    for doc in _retail_docs(fetcher, "retaildemand", date_from, date_to):
        aid, name = _agent(doc)
        lines = [ln for pos in doc.get("_positions") or [] if (ln := _line_from_pos(pos))]
        if not lines:
            continue
        sales.append(
            {
                "id": doc.get("id"),
                "day": str(doc.get("moment") or "")[:10],
                "agent_id": aid if _named(aid, name) else None,
                "sum": round(sum(l["sum"] for l in lines), 2),
                "listed": round(sum(l["qty"] * l["list_price"] for l in lines), 2),
                "units": sum(l["qty"] for l in lines),
                "markdown_units": sum(l["qty"] for l in lines if l["discount_pct"] > 20),
            }
        )
    returns = []
    for doc in _retail_docs(fetcher, "retailsalesreturn", date_from, date_to):
        lines = [ln for pos in doc.get("_positions") or [] if (ln := _line_from_pos(pos))]
        if not lines:
            continue
        returns.append(
            {
                "id": doc.get("id"),
                "day": str(doc.get("moment") or "")[:10],
                "sum": round(sum(l["sum"] for l in lines), 2),
                "units": sum(l["qty"] for l in lines),
            }
        )
    return sales, returns


def collect_demands(fetcher: MsFetcher, date_from: date, date_to: date) -> list[dict]:
    docs = fetcher._documents("demand", date_from, date_to, "agent")
    out = []
    for doc in docs:
        out.append(
            {
                "id": doc.get("id"),
                "day": str(doc.get("moment") or "")[:10],
                "sum": _rub(doc.get("sum")),
            }
        )
    return out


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
    rows = fetcher.rows_all("/report/profit/byproduct", params)
    sell = sum(_rub(r.get("sellSum")) for r in rows)
    ret = sum(_rub(r.get("returnSum")) for r in rows)
    cogs = sum(_rub(r.get("sellCostSum")) - _rub(r.get("returnCostSum")) for r in rows)
    revenue = sell - ret
    profit = revenue - cogs
    return {
        "revenue": round(revenue, 2),
        "cogs": round(cogs, 2),
        "profit": round(profit, 2),
        "margin_pct": round(profit / revenue * 100, 1) if revenue else None,
        "markup_pct": round(profit / cogs * 100, 1) if cogs else None,
    }


def load_raw(client: MoySkladAnalyticsClient, date_from: date, date_to: date) -> tuple[dict, int]:
    fetcher = MsFetcher(client)
    sales, returns = collect_retail(fetcher, date_from, date_to)
    log.info("store_dashboard: sales %s returns %s", len(sales), len(returns))
    demands = collect_demands(fetcher, date_from, date_to)
    log.info("store_dashboard: demands %s", len(demands))
    month_start = date(date_to.year, date_to.month, 1)
    try:
        month_start_ly = month_start.replace(year=month_start.year - 1)
    except ValueError:
        month_start_ly = month_start.replace(year=month_start.year - 1, day=28)
    stock = {
        "now": stock_cost(fetcher),
        "boutique_now": stock_cost(fetcher, store_id=STORE_ANTRASHA_ID),
        "stock_now": stock_cost(fetcher, store_id=STORE_STOCK_ID),
        "month_start": stock_cost(fetcher, on=month_start),
        "month_start_ly": stock_cost(fetcher, on=month_start_ly),
        "month_start_day": month_start.isoformat(),
        "month_start_ly_day": month_start_ly.isoformat(),
    }
    return {
        "sales": sales,
        "returns": returns,
        "demands": demands,
        "stock": stock,
        "fetcher": fetcher,
    }, fetcher.requests


__all__ = [
    "HTTP_TIMEOUT_SEC",
    "load_raw",
    "profit_window",
]
