"""Осень–зима 2026/27 по маркам на 14 декабря 2026.

Закупка — приход в МойСклад минус возвраты покупателей.
Продажи — отчёт прибыльности (все каналы), скидка — из чеков.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict

from ms_mcp import MsMcp

TO = "2026-12-14"
FROM = "2026-01-01 00:00:00"
SALES_FROM = "2026-06-01"
NON_ASSORTMENT = ("Сертификат", "Сертификаты", "Товар ТО")
OZ27 = re.compile(r"ОЗ\s*2027", re.I)
OZ26 = re.compile(r"ОЗ\s*2026", re.I)
OZ25 = re.compile(r"ОЗ\s*2025", re.I)
BRAND_TAIL = re.compile(r"\s*\((муж|жен)\)\s*$", re.I)


def brand_of(name: str | None) -> str:
    if not name:
        return "Без марки"
    cleaned = BRAND_TAIL.sub("", name).strip()
    return cleaned or "Без марки"


def pages(ms: MsMcp, tool: str, args: dict, page: int) -> list[dict]:
    print(f"fetch {tool} page={page} {args.get('filter') or args.get('momentFrom') or ''}", flush=True)
    rows = ms.call_all(tool, args, page=page)
    print(f"  {tool}: {len(rows)}", flush=True)
    return rows


def main() -> None:
    ms = MsMcp()
    raw_variants: list[dict] = []
    for tag in ("ОЗ2027", "ОЗ2026"):
        raw_variants.extend(
            pages(
                ms,
                "assortment_list",
                {
                    "type": "variant",
                    "filter": f"name~{tag}",
                    "includeStockDays": False,
                    "fields": ["name", "code", "buyPrice", "salePrice", "stock", "productId", "archived"],
                },
                100,
            )
        )
    by_id: dict[str, dict] = {}
    for v in raw_variants:
        by_id[v["id"]] = v

    turnover = pages(
        ms,
        "report_turnover_all",
        {"momentFrom": FROM, "momentTo": TO, "groupBy": "variant"},
        1000,
    )
    profit = pages(
        ms,
        "report_profit_byvariant",
        {"momentFrom": FROM, "momentTo": TO, "includeTotals": False},
        1000,
    )
    profit_by_name = {str(r.get("name") or ""): r for r in profit}

    turn_by_id = {r["id"]: r for r in turnover if r.get("id")}
    # Обороты знают варианты, которых поиск ассортимента не отдал (архив).
    for r in turnover:
        name = str(r.get("name") or "")
        if r.get("id") and r["id"] not in by_id and (OZ27.search(name) or OZ26.search(name)):
            by_id[r["id"]] = {
                "id": r["id"],
                "name": name,
                "buyPrice": None,
                "salePrice": None,
                "stock": r.get("stockEnd") or 0,
                "productId": None,
                "fromTurnoverOnly": True,
            }

    product_ids = sorted({v["productId"] for v in by_id.values() if v.get("productId")})
    products: dict[str, dict] = {}
    for i in range(0, len(product_ids), 20):
        chunk = product_ids[i : i + 20]
        data = ms.call(
            "product_list",
            {
                "limit": 100,
                "filter": ";".join(f"id={pid}" for pid in chunk),
                "expand": "supplier",
                "fields": ["name", "pathName", "supplierName"],
            },
        )
        for p in data.get("items") or []:
            products[p["id"]] = p
        print(f"products {min(i + 20, len(product_ids))}/{len(product_ids)}", flush=True)

    receipts = pages(
        ms,
        "retaildemand_list",
        {
            "momentFrom": SALES_FROM,
            "momentTo": TO,
            "applicable": True,
            "expand": "positions.assortment",
        },
        40,
    )
    returns = pages(
        ms,
        "retailsalesreturn_list",
        {
            "momentFrom": SALES_FROM,
            "momentTo": TO,
            "applicable": True,
            "expand": "positions.assortment",
        },
        100,
    )

    def season_flag(name: str, stock_initial: float) -> str | None:
        if OZ27.search(name):
            return "oz2027"
        if OZ26.search(name) and stock_initial <= 0:
            return "oz2026_arrived_2026"
        return None

    variants: dict[str, dict] = {}
    excluded_oz2026 = 0
    for vid, v in by_id.items():
        t = turn_by_id.get(vid) or {}
        name = str(v.get("name") or t.get("name") or "")
        flag = season_flag(name, float(t.get("stockInitial") or 0))
        if OZ26.search(name) and not OZ27.search(name) and flag is None:
            excluded_oz2026 += 1
        if not flag:
            continue
        prod = products.get(v.get("productId") or "") or {}
        path = str(prod.get("pathName") or "")
        top = path.split("/")[0] if path else ""
        if top in NON_ASSORTMENT:
            continue
        p = profit_by_name.get(name) or {}
        variants[vid] = {
            "name": name,
            "flag": flag,
            "brand": brand_of(prod.get("supplierName")),
            "path": path,
            "sale_price": float(v.get("salePrice") or 0),
            "buy_price": float(v.get("buyPrice") or 0),
            "stock_card": float(v.get("stock") or 0),
            "stock_initial": float(t.get("stockInitial") or 0),
            "income": float(t.get("income") or 0),
            "income_cost": float(t.get("incomeCost") or 0),
            "outcome": float(t.get("outcome") or 0),
            "stock_end": float(t.get("stockEnd") or 0),
            "stock_end_cost": float(t.get("stockEndCost") or 0),
            "sell_qty": float(p.get("sellQuantity") or 0),
            "sell_sum": float(p.get("sellSum") or 0),
            "sell_cost": float(p.get("sellCostSum") or 0),
            "return_qty": float(p.get("returnQuantity") or 0),
            "return_sum": float(p.get("returnSum") or 0),
            "return_cost": float(p.get("returnCostSum") or 0),
            "has_profit": bool(p),
            "has_turnover": bool(t),
        }

    known_ids = set(variants)
    sales_lines: dict[str, dict] = defaultdict(lambda: {"qty": 0.0, "list": 0.0, "actual": 0.0, "deep": 0.0})

    def add_positions(docs: list[dict], sign: float) -> tuple[int, int]:
        positions = 0
        matched = 0
        for doc in docs:
            if doc.get("applicable") is False:
                continue
            for pos in doc.get("positions") or []:
                positions += 1
                ass = pos.get("assortment") if isinstance(pos.get("assortment"), dict) else {}
                aid = ass.get("id")
                if aid not in known_ids:
                    continue
                qty = float(pos.get("quantity") or 0) * sign
                price = float(pos.get("price") or 0) / 100.0
                disc = float(pos.get("discount") or 0)
                list_sum = qty * price
                actual = list_sum * (1 - disc / 100.0)
                row = sales_lines[aid]
                row["qty"] += qty
                row["list"] += list_sum
                row["actual"] += actual
                if disc > 20:
                    row["deep"] += qty
                matched += 1
        return positions, matched

    pos_n, pos_hit = add_positions(receipts, 1)
    ret_n, ret_hit = add_positions(returns, -1)

    brands: dict[str, dict] = {}

    def bucket(name: str) -> dict:
        row = brands.get(name)
        if row is None:
            row = {
                "brand": name,
                "variants": 0,
                "models": set(),
                "purchased_qty": 0.0,
                "purchased_cost": 0.0,
                "retail_value": 0.0,
                "sold_qty": 0.0,
                "revenue": 0.0,
                "cogs": 0.0,
                "stock_qty": 0.0,
                "stock_cost": 0.0,
                "list": 0.0,
                "actual": 0.0,
                "deep_qty": 0.0,
                "receipt_qty": 0.0,
                "missing_sale_price_qty": 0.0,
                "no_turnover": 0,
            }
            brands[name] = row
        return row

    missing_profit_sold = 0
    for vid, v in variants.items():
        purchased_qty = v["income"] - v["return_qty"]
        purchased_cost = v["income_cost"] - v["return_cost"]
        sold_qty = v["sell_qty"] - v["return_qty"]
        revenue = v["sell_sum"] - v["return_sum"]
        cogs = v["sell_cost"] - v["return_cost"]
        if purchased_qty < -0.01 or sold_qty < -0.01:
            missing_profit_sold += 1
        b = bucket(v["brand"])
        b["variants"] += 1
        b["models"].add(re.sub(r"\s*\([^()]*\)\s*$", "", v["name"]).strip())
        b["purchased_qty"] += purchased_qty
        b["purchased_cost"] += purchased_cost
        if v["sale_price"] > 0 and purchased_qty > 0:
            b["retail_value"] += purchased_qty * v["sale_price"]
        elif purchased_qty > 0:
            b["missing_sale_price_qty"] += purchased_qty
        b["sold_qty"] += sold_qty
        b["revenue"] += revenue
        b["cogs"] += cogs
        b["stock_qty"] += v["stock_end"]
        b["stock_cost"] += v["stock_end_cost"]
        if not v["has_turnover"] and (v["stock_card"] or v["sell_qty"]):
            b["no_turnover"] += 1
        line = sales_lines.get(vid)
        if line:
            b["list"] += line["list"]
            b["actual"] += line["actual"]
            b["deep_qty"] += line["deep"]
            b["receipt_qty"] += line["qty"]

    def finish(row: dict) -> dict:
        pq, pc, rv = row["purchased_qty"], row["purchased_cost"], row["retail_value"]
        sq, rev, cogs = row["sold_qty"], row["revenue"], row["cogs"]
        listed = row["list"]
        return {
            "brand": row["brand"],
            "variants": row["variants"],
            "models": len(row["models"]),
            "purchased_qty": round(pq, 1),
            "purchased_cost": round(pc),
            "retail_value": round(rv),
            "markup": round(rv / pc, 2) if pc else None,
            "sold_qty": round(sq, 1),
            "revenue": round(rev),
            "cogs": round(cogs),
            "margin": round(rev - cogs),
            "margin_pct": round((rev - cogs) / rev * 100, 1) if rev else None,
            "realized_coef": round(rev / cogs, 2) if cogs else None,
            "unit_gap": round((rev - cogs) / sq) if sq else None,
            "discount_pct": round((listed - row["actual"]) / listed * 100, 1) if listed else None,
            "deep_discount_pct": round(row["deep_qty"] / row["receipt_qty"] * 100, 1) if row["receipt_qty"] else None,
            "sell_through_pct": round(sq / pq * 100, 1) if pq else None,
            "stock_qty": round(row["stock_qty"], 1),
            "stock_cost": round(row["stock_cost"]),
            "receipt_qty": round(row["receipt_qty"], 1),
            "missing_sale_price_qty": round(row["missing_sale_price_qty"], 1),
        }

    rows = [finish(r) for r in brands.values()]
    rows.sort(key=lambda r: -r["purchased_cost"])

    def total_from(items: list[dict]) -> dict:
        pq = sum(r["purchased_qty"] for r in items)
        pc = sum(r["purchased_cost"] for r in items)
        rv = sum(r["retail_value"] for r in items)
        sq = sum(r["sold_qty"] for r in items)
        rev = sum(r["revenue"] for r in items)
        cogs = sum(r["cogs"] for r in items)
        # discount needs raw list/actual — recompute from brands buckets
        return {
            "brands": len(items),
            "variants": sum(r["variants"] for r in items),
            "purchased_qty": round(pq, 1),
            "purchased_cost": round(pc),
            "retail_value": round(rv),
            "markup": round(rv / pc, 2) if pc else None,
            "sold_qty": round(sq, 1),
            "revenue": round(rev),
            "cogs": round(cogs),
            "margin": round(rev - cogs),
            "margin_pct": round((rev - cogs) / rev * 100, 1) if rev else None,
            "realized_coef": round(rev / cogs, 2) if cogs else None,
            "sell_through_pct": round(sq / pq * 100, 1) if pq else None,
            "stock_qty": round(sum(r["stock_qty"] for r in items), 1),
            "stock_cost": round(sum(r["stock_cost"] for r in items)),
        }

    list_sum = sum(b["list"] for b in brands.values())
    actual_sum = sum(b["actual"] for b in brands.values())
    deep = sum(b["deep_qty"] for b in brands.values())
    receipt_qty = sum(b["receipt_qty"] for b in brands.values())
    totals = total_from(rows)
    totals["discount_pct"] = round((list_sum - actual_sum) / list_sum * 100, 1) if list_sum else None
    totals["deep_discount_pct"] = round(deep / receipt_qty * 100, 1) if receipt_qty else None
    totals["receipt_qty"] = round(receipt_qty, 1)

    out = {
        "as_of": TO,
        "totals": totals,
        "brands": rows,
        "diagnostics": {
            "assortment_rows": len(raw_variants),
            "variants_in_season": len(variants),
            "oz2026_left_from_before": excluded_oz2026,
            "turnover_rows": len(turnover),
            "profit_rows": len(profit),
            "receipts": len(receipts),
            "returns": len(returns),
            "positions": pos_n,
            "positions_matched": pos_hit,
            "return_positions": ret_n,
            "return_positions_matched": ret_hit,
            "negative_qty_variants": missing_profit_sold,
            "products": len(products),
        },
    }
    dest = __file__.replace(".py", ".json")
    with open(dest, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print(json.dumps({"totals": totals, "diagnostics": out["diagnostics"], "brands": [r["brand"] for r in rows]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
