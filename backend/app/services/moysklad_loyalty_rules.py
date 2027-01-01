"""Чистые правила кассы: ULID↔UUID, разбор чека и раскладка скидки по позициям."""

from __future__ import annotations

import math
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from zoneinfo import ZoneInfo

from app.services.gift_certificates import new_ulid
from app.services.loyalty_rules import TZ, quote_kopecks

_ULID_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_PII_KEYS = {
    "name",
    "phone",
    "email",
    "birthDate",
    "legalFirstName",
    "legalMiddleName",
    "legalLastName",
    "discountCardNumber",
    "sex",
}

SALE_ID_NAMESPACE = uuid.UUID("6ba7b811-9dad-11d1-80b4-00c04fd430c8")


class LoyaltyApiError(Exception):
    def __init__(
        self,
        status_code: int,
        error: str,
        *,
        parameter: str | None = None,
        error_message: str | None = None,
        code: int | None = None,
    ) -> None:
        super().__init__(error)
        self.status_code = status_code
        self.error = error
        self.parameter = parameter
        self.error_message = error_message or error
        self.code = code if code is not None else _code_for_status(status_code)

    def as_body(self) -> dict:
        item: dict[str, Any] = {
            "error": self.error,
            "code": self.code,
            "error_message": self.error_message,
        }
        if self.parameter:
            item["parameter"] = self.parameter
        return {"errors": [item]}


def _code_for_status(status_code: int) -> int:
    return {
        400: 1000,
        401: 1001,
        403: 1002,
        404: 1003,
        412: 1004,
        503: 1005,
    }.get(status_code, 1000)


def ulid_to_uuid(ulid: str) -> str:
    value = 0
    for char in ulid.strip().upper():
        value = (value << 5) | _ULID_ALPHABET.index(char)
    return str(uuid.UUID(int=value))


def uuid_to_ulid(value: str) -> str:
    number = uuid.UUID(str(value)).int
    chars = [""] * 26
    for index in range(25, -1, -1):
        chars[index] = _ULID_ALPHABET[number & 31]
        number >>= 5
    return "".join(chars)


def sanitize_payload(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: sanitize_payload(item)
            for key, item in value.items()
            if key not in _PII_KEYS
        }
    if isinstance(value, list):
        return [sanitize_payload(item) for item in value]
    return value


def meta_id(entity: Any) -> str | None:
    if not isinstance(entity, dict):
        return None
    meta = entity.get("meta") if isinstance(entity.get("meta"), dict) else {}
    raw = meta.get("id") or entity.get("id")
    text = str(raw).strip() if raw is not None else ""
    return text or None


def meta_href(entity: Any) -> str:
    if not isinstance(entity, dict):
        return ""
    meta = entity.get("meta") if isinstance(entity.get("meta"), dict) else {}
    return str(meta.get("href") or "")


def retail_store_id(body: dict) -> str | None:
    store = body.get("retailStore")
    return meta_id(store) if isinstance(store, dict) else None


def parse_moment(value: Any) -> datetime:
    if isinstance(value, datetime):
        moment = value
    else:
        text = str(value or "").strip()
        if not text:
            return datetime.now(TZ)
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
            try:
                moment = datetime.strptime(text[:19] if "T" in fmt or " " in fmt else text[:10], fmt)
                break
            except ValueError:
                moment = None
        else:
            moment = None
        if moment is None:
            try:
                moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
            except ValueError:
                return datetime.now(TZ)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=TZ)
    return moment


def moscow_date(moment: datetime | None = None) -> date:
    value = moment or datetime.now(TZ)
    if value.tzinfo is None:
        value = value.replace(tzinfo=TZ)
    return value.astimezone(TZ).date()


def document_external_id(body: dict, store_id: str) -> str:
    meta = body.get("meta") if isinstance(body.get("meta"), dict) else {}
    raw = str(meta.get("id") or "").strip()
    if raw:
        return raw[:64]
    name = str(body.get("name") or "").strip()
    moment = str(body.get("moment") or "").strip()
    generated = uuid.uuid5(SALE_ID_NAMESPACE, f"{store_id}|{name}|{moment}")
    return str(generated)


def product_id(position: dict) -> str | None:
    assortment = position.get("assortment") if isinstance(position.get("assortment"), dict) else {}
    return meta_id(assortment)


def line_kopecks(price: Any, quantity: Any) -> int:
    amount = Decimal(str(price or 0)) * Decimal(str(quantity or 0)) * Decimal(100)
    return int(amount.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def is_integer_quantity(quantity: Any) -> bool:
    value = Decimal(str(quantity or 0))
    return value == value.to_integral_value()


def allocate_largest_remainder(
    total: int,
    weights: list[int],
    *,
    fractional_first: list[bool] | None = None,
) -> list[int]:
    if not weights:
        return []
    weight_sum = sum(weights)
    if total <= 0 or weight_sum <= 0:
        return [0] * len(weights)
    floors = [total * weight // weight_sum for weight in weights]
    leftover = total - sum(floors)
    remainders = [total * weight % weight_sum for weight in weights]
    flags = fractional_first or [False] * len(weights)
    order = sorted(
        range(len(weights)),
        key=lambda index: (0 if flags[index] else 1, -remainders[index], index),
    )
    for index in order:
        if leftover <= 0:
            break
        floors[index] += 1
        leftover -= 1
    return floors


def parse_preferred_spend(value: Any) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise LoyaltyApiError(412, "Некорректное количество бонусов", parameter="preferredBonusToSpend")
    try:
        number = Decimal(str(value))
    except Exception as exc:
        raise LoyaltyApiError(
            412,
            "Некорректное количество бонусов",
            parameter="preferredBonusToSpend",
        ) from exc
    if number < 0:
        raise LoyaltyApiError(
            412,
            "Количество бонусов не может быть отрицательным",
            parameter="preferredBonusToSpend",
        )
    return int(math.floor(number))


def _discount_percent(price: Any, discounted: float) -> float:
    original = Decimal(str(price or 0))
    if original <= 0:
        return 0.0
    raw = (original - Decimal(str(discounted))) / original * Decimal(100)
    if raw < 0:
        raw = Decimal(0)
    if raw > 100:
        raw = Decimal(100)
    return float(raw.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _copy_position(position: dict, *, quantity: Any, discounted_price: float) -> dict:
    copied = dict(position)
    copied["quantity"] = quantity
    copied["discountedPrice"] = discounted_price
    copied["discountPercent"] = _discount_percent(position.get("price"), discounted_price)
    return copied


def _split_integer_line(position: dict, line_pay: int) -> list[dict]:
    quantity = int(Decimal(str(position.get("quantity") or 0)))
    if quantity <= 0:
        return [_copy_position(position, quantity=position.get("quantity") or 0, discounted_price=0)]
    unit = line_pay // quantity
    extra = line_pay % quantity
    serials = position.get("sn") if isinstance(position.get("sn"), list) else None
    split_sn = bool(serials) and len(serials) == quantity
    if extra == 0:
        price = float((Decimal(unit) / Decimal(100)).quantize(Decimal("0.01")))
        return [_copy_position(position, quantity=quantity, discounted_price=price)]
    high = float((Decimal(unit + 1) / Decimal(100)).quantize(Decimal("0.01")))
    low = float((Decimal(unit) / Decimal(100)).quantize(Decimal("0.01")))
    first = _copy_position(position, quantity=extra, discounted_price=high)
    second = _copy_position(position, quantity=quantity - extra, discounted_price=low)
    if split_sn:
        first["sn"] = serials[:extra]
        second["sn"] = serials[extra:]
    return [first, second]


def _fractional_line(position: dict, line_pay: int) -> dict:
    quantity = Decimal(str(position.get("quantity") or 0))
    if quantity <= 0:
        return _copy_position(position, quantity=position.get("quantity") or 0, discounted_price=0)
    unit = (Decimal(line_pay) / quantity / Decimal(100)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return _copy_position(position, quantity=position.get("quantity"), discounted_price=float(unit))


def receipt_total_kopecks(positions: list[dict]) -> int:
    total = 0
    for position in positions:
        total += line_kopecks(position.get("discountedPrice", position.get("price")), position.get("quantity"))
    return total


def recalc_positions(
    positions: list,
    *,
    known_customer: bool,
    discount_percent: int | None,
    balance: int,
    transaction_type: str,
    preferred_spend: int | None,
    excluded_ids: set[str],
) -> tuple[list[dict], dict]:
    parsed: list[dict] = []
    eligible_weights: list[int] = []
    eligible_fractional: list[bool] = []
    eligible_indexes: list[int] = []
    excluded_kopecks = 0
    eligible_kopecks = 0

    for raw in positions:
        position = dict(raw) if isinstance(raw, dict) else {}
        amount = line_kopecks(position.get("price"), position.get("quantity"))
        excluded = (product_id(position) or "") in excluded_ids
        parsed.append({"position": position, "amount": amount, "excluded": excluded})
        if excluded:
            excluded_kopecks += amount
        else:
            eligible_kopecks += amount

    spend_requested = preferred_spend
    apply_discount = known_customer
    apply_spend = known_customer and transaction_type == "SPENDING"
    if not apply_discount:
        quote = quote_kopecks(
            eligible_kopecks,
            discount_percent=None,
            balance=0,
            bonus_requested=0,
            allow_zero=True,
        )
    else:
        requested = 0 if not apply_spend else spend_requested
        quote = quote_kopecks(
            eligible_kopecks,
            discount_percent=discount_percent if apply_discount else None,
            balance=balance if apply_spend else 0,
            bonus_requested=requested,
            allow_zero=True,
        )

    for index, item in enumerate(parsed):
        if item["excluded"]:
            continue
        eligible_indexes.append(index)
        eligible_weights.append(item["amount"])
        eligible_fractional.append(not is_integer_quantity(item["position"].get("quantity")))

    allocated = allocate_largest_remainder(
        quote.to_pay_kopecks,
        eligible_weights,
        fractional_first=eligible_fractional,
    )
    pay_by_index = {index: allocated[offset] for offset, index in enumerate(eligible_indexes)}

    result: list[dict] = []
    for index, item in enumerate(parsed):
        position = item["position"]
        if item["excluded"] or not known_customer:
            price = float(Decimal(str(position.get("price") or 0)).quantize(Decimal("0.01")))
            result.append(_copy_position(position, quantity=position.get("quantity"), discounted_price=price))
            continue
        line_pay = pay_by_index.get(index, 0)
        if is_integer_quantity(position.get("quantity")):
            result.extend(_split_integer_line(position, line_pay))
        else:
            result.append(_fractional_line(position, line_pay))

    target = quote.to_pay_kopecks + excluded_kopecks
    actual = receipt_total_kopecks(result)
    if actual != target and result:
        _nudge_eligible_line(result, target - actual, excluded_ids)

    bonus = {
        "spend": quote.spend if apply_spend else 0,
        "to_pay_kopecks": quote.to_pay_kopecks,
        "eligible_kopecks": eligible_kopecks,
        "excluded_kopecks": excluded_kopecks,
        "after_kopecks": quote.after_kopecks,
        "balance": balance if known_customer else 0,
    }
    return result, bonus


def _nudge_eligible_line(positions: list[dict], delta_kopecks: int, excluded_ids: set[str]) -> None:
    if delta_kopecks == 0:
        return
    for index in range(len(positions) - 1, -1, -1):
        position = positions[index]
        if (product_id(position) or "") in excluded_ids:
            continue
        quantity = Decimal(str(position.get("quantity") or 0))
        if quantity <= 0:
            continue
        current_line = line_kopecks(position.get("discountedPrice"), quantity)
        new_line = current_line + delta_kopecks
        if new_line < 0:
            continue
        if is_integer_quantity(quantity):
            positions[index : index + 1] = _split_integer_line(position, new_line)
            return
        unit = (Decimal(new_line) / quantity / Decimal(100)).quantize(
            Decimal("0.01"),
            rounding=ROUND_HALF_UP,
        )
        position["discountedPrice"] = float(unit)
        position["discountPercent"] = _discount_percent(position.get("price"), position["discountedPrice"])
        if line_kopecks(position.get("discountedPrice"), quantity) == new_line:
            return


def returned_total_kopecks(body: dict, excluded_ids: set[str] | None = None) -> int:
    excluded = excluded_ids or set()
    positions = body.get("positions") if isinstance(body.get("positions"), list) else []
    if positions:
        total = 0
        for raw in positions:
            if not isinstance(raw, dict):
                continue
            if (product_id(raw) or "") in excluded:
                continue
            price = raw.get("discountedPrice", raw.get("price"))
            total += line_kopecks(price, raw.get("quantity"))
        return max(total, 0)
    cash = body.get("cashSum") or 0
    nocash = body.get("noCashSum") or 0
    try:
        cash_k = line_kopecks(cash, 1)
    except Exception:
        cash_k = 0
    try:
        nocash_k = int(Decimal(str(nocash or 0)))
    except Exception:
        nocash_k = 0
    return max(cash_k + nocash_k, 0)


def certificate_expire_utc(last_day: date) -> str:
    """Полночь Москвы первого недействующего дня, в UTC."""
    first_invalid = datetime(last_day.year, last_day.month, last_day.day, tzinfo=TZ) + timedelta(days=1)
    utc = first_invalid.astimezone(timezone.utc)
    return utc.strftime("%Y-%m-%d %H:%M:%S")


def new_document_id() -> str:
    return new_ulid()
