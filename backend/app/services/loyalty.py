"""Кошелёк лояльности: счета, начисление, отмена остатка и расчёт чека.

Сервис делает flush; commit — у вызывающего (REST или MCP). Ручной quote
только считает; списание на кассе идёт через LoyaltyAPI.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.models.loyalty import BonusGrant, BonusOperation, LoyaltyAccount
from app.services.gift_certificates import new_ulid
from app.services.loyalty_rules import (
    MAX_AMOUNT,
    MAX_MONTHS,
    MIN_AMOUNT,
    MIN_MONTHS,
    STATUS_ACTIVE,
    active_balance,
    grant_expires_on,
    grant_status,
    moscow_today,
    nearest_expiry,
    normalize_discount,
    quote_check,
)
from app.utils.phone import normalize_ru_phone

SOURCE_GIFTCARD = "giftcard"
SOURCE_MCP = "mcp"
BATCH_LIMIT = 150


class LoyaltyError(Exception):
    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _clean_name(value: str | None) -> str | None:
    if value is None:
        return None
    text = value.strip()
    return text or None


def _require_phone(phone: str) -> str:
    norm = normalize_ru_phone(phone)
    if not norm:
        raise LoyaltyError("Укажите корректный телефон")
    return norm


def _require_amount(amount: int) -> int:
    if isinstance(amount, bool) or not isinstance(amount, int):
        raise LoyaltyError("Сумма бонусов — целое число рублей")
    if amount < MIN_AMOUNT or amount > MAX_AMOUNT:
        raise LoyaltyError(f"Сумма должна быть от {MIN_AMOUNT} до {MAX_AMOUNT}")
    return amount


def _require_months(months: int) -> int:
    if isinstance(months, bool) or not isinstance(months, int):
        raise LoyaltyError("Срок — целое число месяцев")
    if months < MIN_MONTHS or months > MAX_MONTHS:
        raise LoyaltyError(f"Срок должен быть от {MIN_MONTHS} до {MAX_MONTHS} месяцев")
    return months


def _campaign(value: str | None) -> str | None:
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    if len(text) > 128:
        raise LoyaltyError("Кампания не длиннее 128 символов")
    return text


def grant_out(grant: BonusGrant, today=None) -> dict:
    return {
        "id": grant.id,
        "account_id": grant.account_id,
        "amount": grant.amount,
        "remaining": grant.remaining,
        "issued_on": grant.issued_on,
        "expires_on": grant.expires_on,
        "campaign": grant.campaign,
        "comment": grant.comment,
        "employee": grant.employee,
        "source": grant.source,
        "cancelled_at": grant.cancelled_at,
        "created_at": grant.created_at,
        "status": grant_status(grant, today),
    }


def operation_out(row: BonusOperation) -> dict:
    return {
        "id": row.id,
        "grant_id": row.grant_id,
        "kind": row.kind,
        "delta": row.delta,
        "sale_ref": row.sale_ref,
        "employee": row.employee,
        "comment": row.comment,
        "created_at": row.created_at,
    }


def account_summary(account: LoyaltyAccount, today=None) -> dict:
    day = today or moscow_today()
    grants = list(account.grants or [])
    return {
        "id": account.id,
        "phone": account.phone,
        "name": account.name,
        "last_name": account.last_name,
        "discount_percent": account.discount_percent,
        "sex": account.sex,
        "notes": account.notes,
        "purchase_profile": account.purchase_profile,
        "balance": active_balance(grants, day),
        "nearest_expires_on": nearest_expiry(grants, day),
    }


def account_detail(account: LoyaltyAccount, today=None) -> dict:
    day = today or moscow_today()
    grants = list(account.grants or [])
    operations: list[BonusOperation] = []
    for grant in grants:
        operations.extend(grant.operations or [])
    operations.sort(key=lambda row: (row.created_at or _now(), row.id))
    payload = account_summary(account, day)
    payload.update(
        {
            "created_at": account.created_at,
            "updated_at": account.updated_at,
            "grants": [grant_out(grant, day) for grant in grants],
            "operations": [operation_out(row) for row in operations],
        }
    )
    return payload


def _account_query():
    return select(LoyaltyAccount).options(
        selectinload(LoyaltyAccount.grants).selectinload(BonusGrant.operations)
    )


def get_account(db: Session, account_id: str) -> LoyaltyAccount:
    account = db.scalar(_account_query().where(LoyaltyAccount.id == account_id))
    if account is None:
        raise LoyaltyError("Клиент не найден", 404)
    return account


def get_account_by_phone(db: Session, phone: str) -> LoyaltyAccount:
    norm = _require_phone(phone)
    account = db.scalar(_account_query().where(LoyaltyAccount.phone == norm))
    if account is None:
        raise LoyaltyError("Клиент не найден", 404)
    return account


def list_accounts(db: Session, query: str | None = None, limit: int = 50) -> list[dict]:
    if limit < 1 or limit > 200:
        raise LoyaltyError("limit должен быть от 1 до 200")
    stmt = _account_query().order_by(LoyaltyAccount.updated_at.desc(), LoyaltyAccount.id.desc())
    needle = (query or "").strip()
    if needle:
        phone = normalize_ru_phone(needle)
        like = f"%{needle}%"
        filters = [
            LoyaltyAccount.phone.ilike(like),
            LoyaltyAccount.name.ilike(like),
            LoyaltyAccount.last_name.ilike(like),
            LoyaltyAccount.notes.ilike(like),
        ]
        if phone:
            filters.append(LoyaltyAccount.phone == phone)
        stmt = stmt.where(or_(*filters))
    rows = db.scalars(stmt.limit(limit)).all()
    today = moscow_today()
    return [account_summary(row, today) for row in rows]


def get_or_create_account(
    db: Session,
    phone: str,
    *,
    name: str | None = None,
    last_name: str | None = None,
) -> LoyaltyAccount:
    norm = _require_phone(phone)
    account = db.scalar(_account_query().where(LoyaltyAccount.phone == norm))
    clean_name = _clean_name(name)
    clean_last = _clean_name(last_name)
    if account is None:
        nested = db.begin_nested()
        try:
            account = LoyaltyAccount(
                id=new_ulid(),
                phone=norm,
                name=clean_name,
                last_name=clean_last,
                discount_percent=None,
            )
            db.add(account)
            db.flush()
            nested.commit()
            return account
        except IntegrityError:
            nested.rollback()
            account = db.scalar(_account_query().where(LoyaltyAccount.phone == norm))
            if account is None:
                raise
    changed = False
    if clean_name and not account.name:
        account.name = clean_name
        changed = True
    if clean_last and not account.last_name:
        account.last_name = clean_last
        changed = True
    if changed:
        account.updated_at = _now()
        db.flush()
    return account


def update_account(
    db: Session,
    account_id: str,
    *,
    name: str | None = None,
    last_name: str | None = None,
    discount_percent: int | None = None,
    sex: str | None = None,
    notes: str | None = None,
    fields: set[str] | None = None,
) -> LoyaltyAccount:
    account = get_account(db, account_id)
    present = fields if fields is not None else {"name", "last_name", "discount_percent"}
    if "name" in present:
        account.name = _clean_name(name)
    if "last_name" in present:
        account.last_name = _clean_name(last_name)
    if "sex" in present:
        value = (sex or "").strip().upper() or None
        if value not in (None, "MALE", "FEMALE"):
            raise LoyaltyError("Пол: MALE или FEMALE")
        account.sex = value
    if "notes" in present:
        text = (notes or "").strip()
        if len(text) > 4000:
            raise LoyaltyError("Заметка длиннее 4000 символов")
        account.notes = text or None
    if "discount_percent" in present:
        try:
            account.discount_percent = normalize_discount(discount_percent)
        except ValueError as exc:
            raise LoyaltyError(str(exc)) from exc
    account.updated_at = _now()
    db.flush()
    return get_account(db, account.id)


def issue_grant(
    db: Session,
    *,
    phone: str,
    amount: int,
    months: int = 3,
    campaign: str | None = None,
    comment: str | None = None,
    name: str | None = None,
    last_name: str | None = None,
    employee: str | None = None,
    source: str = SOURCE_GIFTCARD,
    issued_on=None,
) -> tuple[LoyaltyAccount, BonusGrant]:
    amount = _require_amount(amount)
    months = _require_months(months)
    campaign_value = _campaign(campaign)
    if source not in (SOURCE_GIFTCARD, SOURCE_MCP):
        raise LoyaltyError("Источник начисления неизвестен")
    day = issued_on or moscow_today()
    account = get_or_create_account(db, phone, name=name, last_name=last_name)
    if campaign_value:
        existing = db.scalar(
            select(BonusGrant.id).where(
                BonusGrant.account_id == account.id,
                BonusGrant.campaign == campaign_value,
                BonusGrant.cancelled_at.is_(None),
            )
        )
        if existing is not None:
            raise LoyaltyError("По этой кампании бонусы клиенту уже начислены")
    grant = BonusGrant(
        id=new_ulid(),
        account_id=account.id,
        amount=amount,
        remaining=amount,
        issued_on=day,
        expires_on=grant_expires_on(day, months),
        campaign=campaign_value,
        comment=(comment.strip() or None) if isinstance(comment, str) else None,
        employee=_clean_name(employee),
        source=source,
    )
    db.add(grant)
    db.flush()
    db.add(
        BonusOperation(
            id=new_ulid(),
            grant_id=grant.id,
            kind="GRANT",
            delta=amount,
            employee=grant.employee,
            comment=grant.comment,
        )
    )
    account.updated_at = _now()
    try:
        db.flush()
    except IntegrityError as exc:
        raise LoyaltyError("По этой кампании бонусы клиенту уже начислены") from exc
    return get_account(db, account.id), grant


def cancel_grant(
    db: Session,
    grant_id: str,
    *,
    reason: str,
    employee: str | None = None,
) -> BonusGrant:
    text = (reason or "").strip()
    if not text:
        raise LoyaltyError("Укажите причину отмены")
    grant = db.get(BonusGrant, grant_id)
    if grant is None:
        raise LoyaltyError("Начисление не найдено", 404)
    from app.services.moysklad_loyalty import lock_account_wallet

    lock_account_wallet(db, grant.account_id)
    db.refresh(grant)
    if grant.cancelled_at is not None:
        raise LoyaltyError("Начисление уже отменено")
    remainder = grant.remaining
    grant.remaining = 0
    grant.cancelled_at = _now()
    db.add(
        BonusOperation(
            id=new_ulid(),
            grant_id=grant.id,
            kind="CANCEL",
            delta=-remainder,
            employee=_clean_name(employee),
            comment=text,
        )
    )
    account = db.get(LoyaltyAccount, grant.account_id)
    if account is not None:
        account.updated_at = _now()
    db.flush()
    return grant


def quote_account(
    db: Session,
    *,
    account_id: str,
    list_amount: float,
    discount_percent: int | None = None,
    bonus_requested: int | None = None,
    discount_set: bool = False,
) -> dict:
    account = get_account(db, account_id)
    today = moscow_today()
    balance = active_balance(account.grants or [], today)
    discount = discount_percent if discount_set else account.discount_percent
    try:
        quote = quote_check(
            list_amount,
            discount_percent=discount,
            balance=balance,
            bonus_requested=bonus_requested,
        )
    except ValueError as exc:
        raise LoyaltyError(str(exc)) from exc
    payload = quote.as_dict()
    payload["account_id"] = account.id
    payload["quote_only"] = True
    return payload


def issue_batch(
    db: Session,
    *,
    recipients: list,
    amount: int,
    campaign: str,
    months: int = 3,
    comment: str | None = None,
    employee: str | None = None,
    source: str = SOURCE_MCP,
    dry_run: bool = True,
) -> dict:
    campaign_value = _campaign(campaign)
    if not campaign_value:
        raise LoyaltyError("Для массового начисления укажите кампанию")
    amount = _require_amount(amount)
    months = _require_months(months)
    if not isinstance(recipients, list) or not recipients:
        raise LoyaltyError("recipients — непустой массив")
    if len(recipients) > BATCH_LIMIT:
        raise LoyaltyError(f"Не больше {BATCH_LIMIT} получателей за один вызов")

    created: list[dict] = []
    skipped: list[dict] = []
    errors: list[dict] = []

    for idx, raw in enumerate(recipients):
        if not isinstance(raw, dict):
            errors.append({"index": idx, "error": "элемент recipients должен быть объектом"})
            continue
        phone_raw = str(raw.get("phone") or "").strip()
        try:
            phone = _require_phone(phone_raw)
        except LoyaltyError as exc:
            errors.append({"index": idx, "phone": phone_raw, "error": exc.message})
            continue
        name = raw.get("name")
        last_name = raw.get("last_name")
        existing_account = db.scalar(select(LoyaltyAccount).where(LoyaltyAccount.phone == phone))
        if existing_account is not None:
            dup = db.scalar(
                select(BonusGrant.id).where(
                    BonusGrant.account_id == existing_account.id,
                    BonusGrant.campaign == campaign_value,
                    BonusGrant.cancelled_at.is_(None),
                )
            )
            if dup is not None:
                skipped.append(
                    {
                        "index": idx,
                        "phone": phone,
                        "reason": "already_granted",
                        "grant_id": dup,
                    }
                )
                continue
        if dry_run:
            created.append(
                {
                    "index": idx,
                    "phone": phone,
                    "name": _clean_name(name) if isinstance(name, str) else None,
                    "last_name": _clean_name(last_name) if isinstance(last_name, str) else None,
                    "amount": amount,
                    "campaign": campaign_value,
                    "dry_run": True,
                }
            )
            continue
        nested = db.begin_nested()
        try:
            account, grant = issue_grant(
                db,
                phone=phone,
                amount=amount,
                months=months,
                campaign=campaign_value,
                comment=comment,
                name=name if isinstance(name, str) else None,
                last_name=last_name if isinstance(last_name, str) else None,
                employee=employee,
                source=source,
            )
            nested.commit()
            created.append(
                {
                    "index": idx,
                    "phone": phone,
                    "account_id": account.id,
                    "grant": grant_out(grant),
                }
            )
        except LoyaltyError as exc:
            nested.rollback()
            if "уже начислены" in exc.message:
                skipped.append({"index": idx, "phone": phone, "reason": "already_granted"})
            else:
                errors.append({"index": idx, "phone": phone, "error": exc.message})
        except Exception as exc:  # noqa: BLE001
            nested.rollback()
            errors.append({"index": idx, "phone": phone, "error": str(exc)})

    return {
        "dry_run": dry_run,
        "campaign": campaign_value,
        "amount": amount,
        "months": months,
        "created_count": len(created),
        "skipped_count": len(skipped),
        "error_count": len(errors),
        "created": created,
        "skipped": skipped,
        "errors": errors,
    }


def journal_matches_remaining(db: Session, grant: BonusGrant) -> bool:
    total = sum(row.delta for row in (grant.operations or []))
    if not grant.operations:
        rows = db.scalars(select(BonusOperation).where(BonusOperation.grant_id == grant.id)).all()
        total = sum(row.delta for row in rows)
    return total == grant.remaining
