"""Касса МойСклад: поиск клиента, пересчёт чека, продажа, возврат и сертификаты.

Сервис делает flush; commit — у вызывающего.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.models.gift_certificate import (
    GiftCertificate,
    GiftCertificateStatus,
    GiftCertificateTransaction,
    GiftTransactionStatus,
)
from app.models.loyalty import BonusGrant, BonusOperation, LoyaltyAccount
from app.models.loyalty_pos import LoyaltyPosDocument
from app.services.gift_certificates import (
    confirmation_is_fresh,
    expire_open_transactions,
    generate_confirm_code,
    hide_phone,
    is_expired,
    new_ulid,
    send_text_sms,
    set_actual_status,
)
from app.services.loyalty import get_or_create_account
from app.services.loyalty_rules import (
    active_balance,
    grant_expires_on,
    moscow_today,
    plan_fifo,
)
from app.services.moysklad_loyalty_rules import (
    LoyaltyApiError,
    certificate_expire_utc,
    document_external_id,
    line_kopecks,
    meta_href,
    meta_id,
    moscow_date,
    parse_moment,
    parse_preferred_spend,
    product_id,
    recalc_positions,
    returned_total_kopecks,
    sanitize_payload,
    ulid_to_uuid,
    uuid_to_ulid,
)
from app.utils.phone import normalize_ru_phone

log = logging.getLogger("app.moysklad_loyalty")

SOURCE_MOYSKLAD = "moysklad"
SOURCE_CERTIFICATE = "certificate"
RETURN_KEEP_DAYS = 14
VERIFY_SMS_TIMEOUT = 8
VERIFY_SMS_TEXT = "Код для списания бонусов ANTRASHA: {code}. Назовите его сотруднику бутика."


def _now_account_lock(db: Session, account_id: str) -> LoyaltyAccount | None:
    return db.scalar(
        select(LoyaltyAccount)
        .where(LoyaltyAccount.id == account_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


def lock_account_wallet(db: Session, account_id: str) -> LoyaltyAccount | None:
    account = _now_account_lock(db, account_id)
    if account is None:
        return None
    db.scalars(
        select(BonusGrant)
        .where(BonusGrant.account_id == account.id)
        .order_by(BonusGrant.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).all()
    return account


def lock_certificate(db: Session, cert_id: str) -> GiftCertificate | None:
    return db.scalar(
        select(GiftCertificate)
        .where(GiftCertificate.id == cert_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


def _account_grants(db: Session, account_id: str) -> list[BonusGrant]:
    return list(
        db.scalars(
            select(BonusGrant)
            .where(BonusGrant.account_id == account_id)
            .order_by(BonusGrant.id)
        ).all()
    )


def _csv_ids(raw: str | None) -> set[str]:
    return {item.strip() for item in (raw or "").split(",") if item.strip()}


def excluded_product_ids() -> set[str]:
    return _csv_ids(settings.moysklad_loyalty_excluded_product_ids)


def _syncid_href(entity: dict | None) -> bool:
    return "/syncid/" in meta_href(entity or {})


def _bind_counterparty(db: Session, account: LoyaltyAccount, entity: dict | None) -> None:
    if not isinstance(entity, dict) or _syncid_href(entity):
        return
    ms_id = meta_id(entity)
    if not ms_id or len(ms_id) > 36:
        return
    if account.ms_counterparty_id == ms_id:
        return
    nested = db.begin_nested()
    try:
        taken = db.scalar(
            select(LoyaltyAccount.id).where(
                LoyaltyAccount.ms_counterparty_id == ms_id,
                LoyaltyAccount.id != account.id,
            )
        )
        if taken is not None:
            nested.rollback()
            return
        account.ms_counterparty_id = ms_id
        db.flush()
        nested.commit()
    except IntegrityError:
        nested.rollback()


def resolve_account(
    db: Session,
    entity: dict | None,
    *,
    phone: str | None = None,
    bind: bool = True,
) -> LoyaltyAccount | None:
    raw_phone = phone
    if raw_phone is None and isinstance(entity, dict):
        raw_phone = entity.get("phone")
    norm = normalize_ru_phone(str(raw_phone or ""))
    account = None
    if norm:
        account = db.scalar(select(LoyaltyAccount).where(LoyaltyAccount.phone == norm))
    if account is None and isinstance(entity, dict) and not _syncid_href(entity):
        ms_id = meta_id(entity)
        if ms_id:
            account = db.scalar(
                select(LoyaltyAccount).where(LoyaltyAccount.ms_counterparty_id == ms_id)
            )
    if account is not None and bind:
        _bind_counterparty(db, account, entity if isinstance(entity, dict) else None)
    return account


def ensure_account_from_agent(db: Session, entity: dict | None) -> LoyaltyAccount | None:
    """Карточка для клиента МойСклад: найти или завести по телефону на первом чеке."""
    account = resolve_account(db, entity)
    if account is not None:
        return account
    if not isinstance(entity, dict):
        return None
    phone = normalize_ru_phone(str(entity.get("phone") or ""))
    if not phone:
        return None
    name, last_name = _names_from_entity(entity)
    account = get_or_create_account(db, phone, name=name, last_name=last_name)
    sex = str(entity.get("sex") or "").strip().upper()
    if sex in {"MALE", "FEMALE"} and not account.sex:
        account.sex = sex
    _bind_counterparty(db, account, entity)
    return account


def _names_from_entity(entity: dict) -> tuple[str | None, str | None]:
    first = str(entity.get("legalFirstName") or "").strip() or None
    last = str(entity.get("legalLastName") or "").strip() or None
    if first or last:
        return first, last
    full = str(entity.get("name") or "").strip()
    if not full:
        return None, None
    parts = full.split()
    if len(parts) == 1:
        return parts[0], None
    return parts[0], " ".join(parts[1:])


def create_or_find_counterparty(db: Session, body: dict) -> None:
    phone = body.get("phone")
    if not normalize_ru_phone(str(phone or "")):
        raise LoyaltyApiError(400, "Укажите телефон покупателя", parameter="phone")
    name, last_name = _names_from_entity(body)
    account = get_or_create_account(db, str(phone), name=name, last_name=last_name)
    _bind_counterparty(db, account, body)


def counterparty_balance(db: Session, body: dict) -> dict:
    account = ensure_account_from_agent(db, body)
    balance = 0
    if account is not None:
        balance = active_balance(_account_grants(db, account.id), moscow_today())
    return {"bonusProgram": {"agentBonusBalance": balance}}


def recalc_sale(db: Session, body: dict) -> dict:
    agent = body.get("agent") if isinstance(body.get("agent"), dict) else {}
    account = ensure_account_from_agent(db, agent)
    today = moscow_today()
    known = account is not None
    balance = active_balance(_account_grants(db, account.id), today) if account else 0
    discount = account.discount_percent if account else None
    program = body.get("bonusProgram") if isinstance(body.get("bonusProgram"), dict) else {}
    transaction_type = "SPENDING" if program.get("transactionType") == "SPENDING" else "EARNING"
    preferred = None
    if transaction_type == "SPENDING":
        preferred = parse_preferred_spend(program.get("preferredBonusToSpend"))
    positions_in = body.get("positions") if isinstance(body.get("positions"), list) else []
    positions, quote = recalc_positions(
        positions_in,
        known_customer=known,
        discount_percent=discount,
        balance=balance,
        transaction_type=transaction_type,
        preferred_spend=preferred,
        excluded_ids=excluded_product_ids(),
    )
    spend = quote["spend"]
    response = dict(body)
    response["agent"] = agent
    response["positions"] = positions
    response["bonusProgram"] = {
        "transactionType": transaction_type,
        "agentBonusBalance": balance if known else 0,
        "bonusValueToSpend": spend,
        "bonusValueToEarn": 0,
        "agentBonusBalanceAfter": (balance - spend) if known else 0,
        "paidByBonusPoints": spend,
        "receiptExtraInfo": "",
    }
    response["needVerification"] = spend > 0
    return response


def verify_spend(db: Session, body: dict) -> dict:
    entity = {
        "phone": body.get("phone"),
        "meta": {"id": body.get("counterpartyId")},
    }
    account = resolve_account(
        db,
        entity,
        phone=str(body.get("phone") or "") or None,
        bind=False,
    )
    if account is None:
        raise LoyaltyApiError(412, "Клиент не найден", parameter="counterpartyId")
    code = generate_confirm_code(4)
    text = VERIFY_SMS_TEXT.format(code=code)
    result = send_text_sms(
        account.phone,
        text,
        timeout=VERIFY_SMS_TIMEOUT,
        log_disabled=False,
    )
    if not settings.mts_sms_enabled:
        message = "Тестовый режим, SMS не отправлена"
    elif not result.get("sent"):
        raise LoyaltyApiError(503, "Не удалось отправить SMS")
    else:
        message = f"Код отправлен на номер {hide_phone(account.phone)}"
    return {
        "verificationCode": code,
        "timeForRepeat": 60,
        "messageForCashier": message[:140],
    }


def _insert_document(db: Session, document: LoyaltyPosDocument) -> bool:
    nested = db.begin_nested()
    try:
        db.add(document)
        db.flush()
        nested.commit()
        return True
    except IntegrityError:
        nested.rollback()
        return False


def _lock_certificates(db: Session, cert_ids: list[str]) -> list[GiftCertificate]:
    if not cert_ids:
        return []
    return list(
        db.scalars(
            select(GiftCertificate)
            .where(GiftCertificate.id.in_(cert_ids))
            .order_by(GiftCertificate.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).all()
    )


def find_certificate(db: Session, *, name: str | None = None, ms_id: str | None = None) -> GiftCertificate | None:
    if name:
        cert = db.scalar(select(GiftCertificate).where(GiftCertificate.code == name.strip()))
        if cert is not None:
            return cert
    if ms_id:
        try:
            ulid = uuid_to_ulid(ms_id)
        except Exception:
            ulid = None
        if ulid:
            cert = db.get(GiftCertificate, ulid)
            if cert is not None:
                return cert
        cert = db.get(GiftCertificate, ms_id)
        if cert is not None:
            return cert
    return None


def _confirmed_transaction(
    db: Session,
    cert: GiftCertificate,
    *,
    expire_confirmed: bool,
    require_fresh: bool,
) -> GiftCertificateTransaction | None:
    expire_open_transactions(db, cert, include_confirmed=expire_confirmed)
    if not cert.actual_tran_id:
        return None
    tran = db.get(GiftCertificateTransaction, cert.actual_tran_id)
    if tran is None or tran.cert_id != cert.id:
        return None
    if tran.status != GiftTransactionStatus.CONFIRMED.value:
        return None
    if require_fresh and not confirmation_is_fresh(tran):
        return None
    return tran


def apply_sale(db: Session, body: dict, store_id: str) -> None:
    external_id = document_external_id(body, store_id)
    existing = db.scalar(
        select(LoyaltyPosDocument).where(
            LoyaltyPosDocument.kind == "SALE",
            LoyaltyPosDocument.external_id == external_id,
        )
    )
    if existing is not None:
        return

    moment = parse_moment(body.get("moment"))
    day = moscow_date(moment)
    agent = body.get("agent") if isinstance(body.get("agent"), dict) else {}
    program = body.get("bonusProgram") if isinstance(body.get("bonusProgram"), dict) else {}
    requested = 0
    raw_spend = program.get("bonusValueToSpend")
    if raw_spend not in (None, ""):
        try:
            requested = max(int(Decimal(str(raw_spend))), 0)
        except Exception:
            requested = 0

    positions = body.get("positions") if isinstance(body.get("positions"), list) else []
    excluded = excluded_product_ids()
    eligible = 0
    for raw in positions:
        if not isinstance(raw, dict):
            continue
        if (product_id(raw) or "") in excluded:
            continue
        price = raw.get("discountedPrice", raw.get("price"))
        eligible += line_kopecks(price, raw.get("quantity"))

    payload = sanitize_payload(body)
    if not isinstance(payload, dict):
        payload = {}
    else:
        payload = dict(payload)
    payload["_excluded_product_ids"] = sorted(excluded)
    document = LoyaltyPosDocument(
        id=new_ulid(),
        kind="SALE",
        external_id=external_id,
        retail_store_id=store_id,
        eligible_kopecks=eligible,
        bonus_requested=requested,
        bonus_applied=0,
        payload=payload,
    )
    if not _insert_document(db, document):
        return

    issues: list[str] = []
    account = ensure_account_from_agent(db, agent)
    applied = 0
    if account is not None:
        lock_account_wallet(db, account.id)
        grants = _account_grants(db, account.id)
        available = active_balance(grants, day)
        applied = min(requested, available)
        if applied < requested:
            issues.append(f"Недостаточно бонусов: запрошено {requested}, списано {applied}")
        if applied > 0:
            by_id = {grant.id: grant for grant in grants}
            for grant_id, take in plan_fifo(grants, applied, day):
                grant = by_id[grant_id]
                grant.remaining -= take
                db.add(
                    BonusOperation(
                        id=new_ulid(),
                        grant_id=grant.id,
                        kind="SPEND",
                        delta=-take,
                        sale_ref=external_id,
                    )
                )
        document.account_id = account.id
        account.updated_at = datetime.now(timezone.utc)
    elif requested > 0:
        issues.append("Клиент не найден, бонусы не списаны")

    gift_cards = body.get("giftCards") if isinstance(body.get("giftCards"), list) else []
    cert_ids: list[str] = []
    resolved_cards: list[tuple[dict, GiftCertificate | None]] = []
    for card in gift_cards:
        if not isinstance(card, dict):
            continue
        cert = find_certificate(db, name=str(card.get("name") or "") or None, ms_id=str(card.get("id") or "") or None)
        resolved_cards.append((card, cert))
        if cert is not None:
            cert_ids.append(cert.id)
    locked = {cert.id: cert for cert in _lock_certificates(db, cert_ids)}
    for card, cert in resolved_cards:
        if cert is None:
            issues.append("Сертификат не найден")
            continue
        cert = locked.get(cert.id, cert)
        set_actual_status(cert)
        payment = card.get("paymentSum") or 0
        try:
            pay_kopecks = int(Decimal(str(payment)))
        except Exception:
            pay_kopecks = 0
        pay_rubles = Decimal(pay_kopecks) / Decimal(100)
        tran = _confirmed_transaction(db, cert, expire_confirmed=False, require_fresh=False)
        if cert.kind != "paid" or tran is None:
            issues.append(f"Сертификат {cert.code} не подтверждён для кассы")
            continue
        if pay_rubles <= 0:
            issues.append(f"Сертификат {cert.code}: сумма оплаты не указана")
            continue
        confirmed = abs(Decimal(str(tran.amount)))
        charge = min(Decimal(str(cert.amount)), confirmed, pay_rubles)
        if charge <= 0:
            issues.append(f"Сертификат {cert.code}: нечего списывать")
            continue
        cert.amount = float(Decimal(str(cert.amount)) - charge)
        tran.amount = float(-charge)
        tran.status = GiftTransactionStatus.DONE.value
        set_actual_status(cert, day)
        if pay_rubles > confirmed:
            issues.append(f"Сертификат {cert.code}: сумма кассы больше подтверждённой")

    document.bonus_applied = applied
    document.issue = "; ".join(issues) or None
    if document.issue:
        log.warning("loyalty sale %s: %s", external_id, document.issue)
    db.flush()


def _sale_spend_ops(db: Session, sale_external_id: str) -> list[BonusOperation]:
    return list(
        db.scalars(
            select(BonusOperation)
            .where(
                BonusOperation.kind == "SPEND",
                BonusOperation.sale_ref == sale_external_id,
            )
            .order_by(BonusOperation.created_at, BonusOperation.id)
        ).all()
    )


def _returned_by_grant(db: Session, sale: LoyaltyPosDocument) -> dict[str, int]:
    returns = db.scalars(
        select(LoyaltyPosDocument).where(
            LoyaltyPosDocument.kind == "RETURN",
            LoyaltyPosDocument.sale_id == sale.id,
        )
    ).all()
    refs = [row.external_id for row in returns]
    totals: dict[str, int] = {}
    if not refs:
        return totals
    rows = db.scalars(
        select(BonusOperation).where(
            BonusOperation.kind == "RETURN",
            BonusOperation.sale_ref.in_(refs),
        )
    ).all()
    for row in rows:
        totals[row.grant_id] = totals.get(row.grant_id, 0) + row.delta
    return totals


def _restore_to_grant(
    db: Session,
    grant: BonusGrant,
    amount: int,
    *,
    return_day: date,
    sale_ref: str,
) -> None:
    still_valid = (
        grant.cancelled_at is None
        and grant.expires_on >= return_day + timedelta(days=RETURN_KEEP_DAYS)
    )
    if still_valid:
        grant.remaining += amount
        db.add(
            BonusOperation(
                id=new_ulid(),
                grant_id=grant.id,
                kind="RETURN",
                delta=amount,
                sale_ref=sale_ref,
            )
        )
        return
    expires = max(grant.expires_on, return_day + timedelta(days=RETURN_KEEP_DAYS))
    restored = BonusGrant(
        id=new_ulid(),
        account_id=grant.account_id,
        amount=amount,
        remaining=amount,
        issued_on=return_day,
        expires_on=expires,
        campaign=None,
        comment="Возврат с кассы",
        source=SOURCE_MOYSKLAD,
    )
    db.add(restored)
    db.flush()
    db.add(
        BonusOperation(
            id=new_ulid(),
            grant_id=restored.id,
            kind="GRANT",
            delta=amount,
            sale_ref=sale_ref,
        )
    )
    db.add(
        BonusOperation(
            id=new_ulid(),
            grant_id=grant.id,
            kind="RETURN",
            delta=amount,
            sale_ref=sale_ref,
        )
    )
    db.add(
        BonusOperation(
            id=new_ulid(),
            grant_id=grant.id,
            kind="CANCEL",
            delta=-amount,
            sale_ref=sale_ref,
            comment="Возврат с кассы",
        )
    )


def _sale_excluded_ids(sale: LoyaltyPosDocument) -> set[str]:
    payload = sale.payload if isinstance(sale.payload, dict) else {}
    stored = payload.get("_excluded_product_ids")
    if isinstance(stored, list):
        return {str(item) for item in stored if str(item).strip()}
    return excluded_product_ids()


def apply_return(db: Session, body: dict, store_id: str) -> None:
    external_id = document_external_id(body, store_id)
    existing = db.scalar(
        select(LoyaltyPosDocument).where(
            LoyaltyPosDocument.kind == "RETURN",
            LoyaltyPosDocument.external_id == external_id,
        )
    )
    if existing is not None:
        return

    demand = body.get("demand") if isinstance(body.get("demand"), dict) else {}
    sale_external = meta_id(demand)
    sale = None
    if sale_external:
        sale = db.scalar(
            select(LoyaltyPosDocument)
            .where(
                LoyaltyPosDocument.kind == "SALE",
                LoyaltyPosDocument.external_id == sale_external,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )

    excluded = _sale_excluded_ids(sale) if sale is not None else excluded_product_ids()
    returned_total = returned_total_kopecks(body, excluded)
    document = LoyaltyPosDocument(
        id=new_ulid(),
        kind="RETURN",
        external_id=external_id,
        sale_id=sale.id if sale is not None else None,
        account_id=sale.account_id if sale is not None else None,
        retail_store_id=store_id,
        eligible_kopecks=returned_total,
        bonus_requested=0,
        bonus_applied=0,
        payload=sanitize_payload(body),
    )
    if not _insert_document(db, document):
        return

    if sale is None:
        document.issue = "Продажа не найдена"
        db.flush()
        return

    issues: list[str] = []
    payload = sale.payload if isinstance(sale.payload, dict) else {}
    if payload.get("giftCards"):
        issues.append("Проверьте сертификат вручную")

    moment = parse_moment(body.get("moment"))
    day = moscow_date(moment)
    eligible = sale.eligible_kopecks or 0
    spent = sale.bonus_applied or 0

    if sale.account_id:
        lock_account_wallet(db, sale.account_id)

    previous_returns = db.scalars(
        select(LoyaltyPosDocument).where(
            LoyaltyPosDocument.kind == "RETURN",
            LoyaltyPosDocument.sale_id == sale.id,
            LoyaltyPosDocument.id != document.id,
        )
    ).all()
    previous_returned = sum(row.eligible_kopecks or 0 for row in previous_returns)
    already = sum(row.bonus_applied or 0 for row in previous_returns)
    cumulative = min(previous_returned + returned_total, eligible) if eligible > 0 else 0
    if eligible > 0 and spent > 0:
        target = spent if cumulative >= eligible else spent * cumulative // eligible
    else:
        target = 0
    to_return = max(target - already, 0)
    restored = 0

    if sale.account_id and to_return > 0:
        spend_ops = list(reversed(_sale_spend_ops(db, sale.external_id)))
        restored_map = _returned_by_grant(db, sale)
        left = to_return
        for op in spend_ops:
            if left <= 0:
                break
            spent_here = -op.delta
            already_here = restored_map.get(op.grant_id, 0)
            available = max(spent_here - already_here, 0)
            take = min(available, left)
            if take <= 0:
                continue
            grant = db.get(BonusGrant, op.grant_id)
            if grant is None:
                continue
            db.refresh(grant)
            _restore_to_grant(db, grant, take, return_day=day, sale_ref=external_id)
            restored_map[op.grant_id] = already_here + take
            left -= take
            restored += take
        if left > 0:
            issues.append("Не удалось вернуть все бонусы")
        account = db.get(LoyaltyAccount, sale.account_id)
        if account is not None:
            account.updated_at = datetime.now(timezone.utc)

    document.bonus_applied = restored
    document.issue = "; ".join(issues) or None
    if document.issue:
        log.warning("loyalty return %s: %s", external_id, document.issue)
    db.flush()


def giftcard_lookup(db: Session, name: str) -> dict:
    cert = find_certificate(db, name=name)
    if cert is None:
        raise LoyaltyApiError(404, "Сертификат не найден", parameter="name")
    set_actual_status(cert)
    expire_open_transactions(db, cert, include_confirmed=False)
    status = "INVALID"
    current = 0
    initial = int((Decimal(str(cert.nominal if cert.nominal is not None else cert.amount)) * 100).quantize(Decimal("1")))
    if cert.status == GiftCertificateStatus.EXPIRED.value or is_expired(cert):
        status = "EXPIRED"
    elif cert.status == GiftCertificateStatus.USED.value or cert.amount <= 0:
        status = "REDEEMED"
    elif cert.status == GiftCertificateStatus.CANCELLED.value:
        status = "INVALID"
    elif cert.kind != "paid":
        status = "INVALID"
    else:
        tran = _confirmed_transaction(db, cert, expire_confirmed=False, require_fresh=True)
        if tran is None or cert.status != GiftCertificateStatus.ACTIVE.value:
            status = "INVALID"
        else:
            confirmed = abs(Decimal(str(tran.amount)))
            available = min(Decimal(str(cert.amount)), confirmed)
            current = int((available * 100).quantize(Decimal("1")))
            if Decimal(str(cert.amount)) < Decimal(str(cert.nominal or cert.amount)):
                status = "PARTIALLY_REDEEMED"
            else:
                status = "CAN_BE_USED"
    payload = {
        "name": cert.code,
        "id": ulid_to_uuid(cert.id),
        "status": status,
        "currentBalance": current,
        "initialBalance": initial,
    }
    if not cert.indefinite and cert.created_at and cert.period:
        last_day = cert.created_at + timedelta(days=cert.period - 1)
        payload["expireDate"] = certificate_expire_utc(last_day)
    return payload


def confirm_certificate_for_pos(db: Session, cert: GiftCertificate, confirm_code: str) -> GiftCertificate:
    locked = lock_certificate(db, cert.id)
    if locked is None:
        raise LoyaltyApiError(404, "Сертификат не найден")
    cert = locked
    set_actual_status(cert)
    expire_open_transactions(db, cert)
    if cert.kind != "paid":
        raise LoyaltyApiError(400, "Для кассы подходит только оплаченный сертификат")
    if cert.status != GiftCertificateStatus.ACTIVE.value:
        raise LoyaltyApiError(400, f"Сертификат сейчас: {cert.status}")
    if not cert.actual_tran_id:
        raise LoyaltyApiError(400, "Сначала отправьте код подтверждения")
    tran = db.get(GiftCertificateTransaction, cert.actual_tran_id)
    if tran is None or tran.cert_id != cert.id:
        raise LoyaltyApiError(404, "Активная операция не найдена")
    if tran.status == GiftTransactionStatus.CONFIRMED.value:
        return cert
    if tran.status in (GiftTransactionStatus.DONE.value, GiftTransactionStatus.CANCELLED.value):
        raise LoyaltyApiError(400, "Код уже использован или истёк")
    if confirm_code.strip() != (tran.confirm_code or ""):
        raise LoyaltyApiError(400, "Неверный код подтверждения")
    tran.status = GiftTransactionStatus.CONFIRMED.value
    db.flush()
    return cert


def convert_certificate_to_bonuses(
    db: Session,
    cert: GiftCertificate,
    *,
    employee: str | None = None,
) -> tuple[GiftCertificate, BonusGrant]:
    locked = lock_certificate(db, cert.id)
    if locked is None:
        raise LoyaltyApiError(404, "Сертификат не найден")
    cert = locked
    set_actual_status(cert)
    if cert.kind != "marketing":
        raise LoyaltyApiError(400, "В бонусы переводится только маркетинговый сертификат")
    if cert.status != GiftCertificateStatus.ACTIVE.value:
        raise LoyaltyApiError(400, f"Сертификат сейчас: {cert.status}")
    amount_dec = Decimal(str(cert.amount))
    if amount_dec != amount_dec.to_integral_value():
        raise LoyaltyApiError(400, "Дробный остаток сертификата нельзя перевести в бонусы")
    amount = int(amount_dec)
    if amount <= 0:
        raise LoyaltyApiError(400, "На сертификате нет остатка")
    phone = normalize_ru_phone(cert.phone)
    if not phone:
        raise LoyaltyApiError(400, "У сертификата нет корректного телефона")
    today = moscow_today()
    if cert.indefinite or not cert.created_at or not cert.period:
        expires = grant_expires_on(today, 3)
    else:
        expires = cert.created_at + timedelta(days=cert.period - 1)
        if expires < today:
            raise LoyaltyApiError(400, "Срок сертификата истёк")
    account = get_or_create_account(db, phone, name=cert.name, last_name=cert.last_name)
    lock_account_wallet(db, account.id)
    campaign = f"CERT:{cert.code}"
    existing = db.scalar(
        select(BonusGrant.id).where(
            BonusGrant.account_id == account.id,
            BonusGrant.campaign == campaign,
            BonusGrant.cancelled_at.is_(None),
        )
    )
    if existing is not None:
        raise LoyaltyApiError(400, "Этот сертификат уже переведён в бонусы")
    grant = BonusGrant(
        id=new_ulid(),
        account_id=account.id,
        amount=amount,
        remaining=amount,
        issued_on=today,
        expires_on=expires,
        campaign=campaign,
        comment=f"Сертификат {cert.code}",
        employee=employee,
        source=SOURCE_CERTIFICATE,
    )
    db.add(grant)
    db.flush()
    db.add(
        BonusOperation(
            id=new_ulid(),
            grant_id=grant.id,
            kind="GRANT",
            delta=amount,
            employee=employee,
            comment=grant.comment,
        )
    )
    cert.amount = 0
    set_actual_status(cert, today)
    account.updated_at = datetime.now(timezone.utc)
    db.flush()
    return cert, grant
