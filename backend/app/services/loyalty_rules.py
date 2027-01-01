"""Правила кошелька: срок, статус, FIFO и расчёт чека.

Деньги чека считаются в целых копейках. В API суммы чека — рубли, как у
сертификатов, но без двоичной погрешности float: внутри всегда копейки.
Бонусы — целые рубли. Скидка округляется half-up до копейки; потолок
списания — 50% суммы после скидки, вниз до целого рубля.
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Iterable, Protocol
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Moscow")

ALLOWED_DISCOUNTS = (5, 10, 15)
DEFAULT_MONTHS = 3
MIN_MONTHS = 1
MAX_MONTHS = 24
MIN_AMOUNT = 1
MAX_AMOUNT = 100_000

STATUS_CANCELLED = "CANCELLED"
STATUS_USED = "USED"
STATUS_EXPIRED = "EXPIRED"
STATUS_ACTIVE = "ACTIVE"


class GrantLike(Protocol):
    id: str
    remaining: int
    issued_on: date
    expires_on: date
    cancelled_at: datetime | None


def moscow_today(now: datetime | None = None) -> date:
    moment = now or datetime.now(TZ)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=TZ)
    return moment.astimezone(TZ).date()


def add_calendar_months(start: date, months: int) -> date:
    """Сдвиг на календарные месяцы: день сохраняется или садится на конец месяца."""
    month_index = start.month - 1 + months
    year = start.year + month_index // 12
    month = month_index % 12 + 1
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, min(start.day, last_day))


def grant_expires_on(issued_on: date, months: int = DEFAULT_MONTHS) -> date:
    """Последний день действия включительно. 2027-01-01 + 3 месяца → 2027-04-01."""
    if months < MIN_MONTHS or months > MAX_MONTHS:
        raise ValueError(f"Срок должен быть от {MIN_MONTHS} до {MAX_MONTHS} месяцев")
    return add_calendar_months(issued_on, months)


def grant_status(grant: GrantLike, today: date | None = None) -> str:
    day = today or moscow_today()
    if grant.cancelled_at is not None:
        return STATUS_CANCELLED
    if grant.remaining == 0:
        return STATUS_USED
    if grant.expires_on < day:
        return STATUS_EXPIRED
    return STATUS_ACTIVE


def active_balance(grants: Iterable[GrantLike], today: date | None = None) -> int:
    day = today or moscow_today()
    return sum(grant.remaining for grant in grants if grant_status(grant, day) == STATUS_ACTIVE)


def nearest_expiry(grants: Iterable[GrantLike], today: date | None = None) -> date | None:
    day = today or moscow_today()
    dates = [
        grant.expires_on
        for grant in grants
        if grant_status(grant, day) == STATUS_ACTIVE
    ]
    return min(dates) if dates else None


def fifo_sort_key(grant: GrantLike) -> tuple:
    return (grant.expires_on, grant.issued_on, grant.id)


def plan_fifo(
    grants: Iterable[GrantLike],
    amount: int,
    today: date | None = None,
) -> list[tuple[str, int]]:
    """Порядок списания: expires_on, issued_on, id. Сумма — целые рубли."""
    if amount < 0:
        raise ValueError("Сумма списания не может быть отрицательной")
    day = today or moscow_today()
    left = amount
    plan: list[tuple[str, int]] = []
    ordered = sorted(
        (grant for grant in grants if grant_status(grant, day) == STATUS_ACTIVE),
        key=fifo_sort_key,
    )
    for grant in ordered:
        if left <= 0:
            break
        take = min(grant.remaining, left)
        if take <= 0:
            continue
        plan.append((grant.id, take))
        left -= take
    return plan


def normalize_discount(value: int | None) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value not in ALLOWED_DISCOUNTS:
        raise ValueError("Скидка может быть 5, 10, 15 или без скидки")
    return value


def rubles_to_kopecks(value: int | float | str | Decimal) -> int:
    amount = Decimal(str(value))
    kopecks = (amount * Decimal(100)).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return int(kopecks)


def kopecks_to_rubles(kopecks: int) -> float:
    return float((Decimal(kopecks) / Decimal(100)).quantize(Decimal("0.01")))


def round_half_up_kopecks(list_kopecks: int, discount_percent: int) -> int:
    raw = Decimal(list_kopecks) * Decimal(discount_percent) / Decimal(100)
    return int(raw.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


@dataclass(frozen=True)
class CheckQuote:
    list_kopecks: int
    discount_percent: int | None
    discount_kopecks: int
    after_kopecks: int
    cap_rubles: int
    balance: int
    bonus_requested: int | None
    spend: int
    to_pay_kopecks: int

    def as_dict(self) -> dict:
        return {
            "list_amount": kopecks_to_rubles(self.list_kopecks),
            "discount_percent": self.discount_percent,
            "discount_amount": kopecks_to_rubles(self.discount_kopecks),
            "after": kopecks_to_rubles(self.after_kopecks),
            "cap": self.cap_rubles,
            "balance": self.balance,
            "bonus_requested": self.bonus_requested,
            "spend": self.spend,
            "to_pay": kopecks_to_rubles(self.to_pay_kopecks),
        }


def quote_kopecks(
    list_kopecks: int,
    *,
    discount_percent: int | None,
    balance: int,
    bonus_requested: int | None = None,
    allow_zero: bool = False,
) -> CheckQuote:
    """Расчёт чека в копейках. spend = min(requested or cap, balance, cap)."""
    discount = normalize_discount(discount_percent)
    if list_kopecks < 0 or (list_kopecks == 0 and not allow_zero):
        raise ValueError("Сумма чека должна быть больше нуля")
    if balance < 0:
        raise ValueError("Баланс не может быть отрицательным")
    if bonus_requested is not None:
        if isinstance(bonus_requested, bool) or not isinstance(bonus_requested, int):
            raise ValueError("Запрошенные бонусы — целое число рублей")
        if bonus_requested < 0:
            raise ValueError("Запрошенные бонусы не могут быть отрицательными")

    discount_kopecks = 0 if discount is None else round_half_up_kopecks(list_kopecks, discount)
    after_kopecks = list_kopecks - discount_kopecks
    cap_rubles = after_kopecks // 200
    wanted = cap_rubles if bonus_requested is None else bonus_requested
    spend = min(wanted, balance, cap_rubles)
    to_pay_kopecks = after_kopecks - spend * 100
    return CheckQuote(
        list_kopecks=list_kopecks,
        discount_percent=discount,
        discount_kopecks=discount_kopecks,
        after_kopecks=after_kopecks,
        cap_rubles=cap_rubles,
        balance=balance,
        bonus_requested=bonus_requested,
        spend=spend,
        to_pay_kopecks=to_pay_kopecks,
    )


def quote_check(
    list_amount: int | float | str | Decimal,
    *,
    discount_percent: int | None,
    balance: int,
    bonus_requested: int | None = None,
) -> CheckQuote:
    """Расчёт чека без записи. spend = min(requested or cap, balance, cap)."""
    return quote_kopecks(
        rubles_to_kopecks(list_amount),
        discount_percent=discount_percent,
        balance=balance,
        bonus_requested=bonus_requested,
    )
