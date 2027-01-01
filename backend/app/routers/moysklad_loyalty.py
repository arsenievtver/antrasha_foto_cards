"""LoyaltyAPI МойСклад. Публичный путь после nginx: /api/moysklad/loyalty/1.0."""

from __future__ import annotations

import logging
import secrets
from typing import Any

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.services.moysklad_loyalty import (
    apply_return,
    apply_sale,
    counterparty_balance,
    create_or_find_counterparty,
    giftcard_lookup,
    recalc_sale,
    verify_spend,
)
from app.services.moysklad_loyalty_rules import LoyaltyApiError, retail_store_id

log = logging.getLogger("app.moysklad_loyalty")

router = APIRouter(prefix="/moysklad/loyalty/1.0", tags=["moysklad-loyalty"])

AUTH_HEADER = "Lognex-Discount-API-Auth-Token"


def _error(exc: LoyaltyApiError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content=exc.as_body())


def _not_found() -> JSONResponse:
    return _error(LoyaltyApiError(404, "Метод недоступен"))


def _configured() -> bool:
    return settings.moysklad_loyalty_configured


def _check_token(request: Request) -> None:
    expected = str(settings.moysklad_loyalty_token or "").strip().encode("utf-8")
    given = (request.headers.get(AUTH_HEADER) or "").encode("utf-8")
    if not expected or not secrets.compare_digest(given, expected):
        raise LoyaltyApiError(401, "Недействительный токен авторизации")


def _check_store(store_id: str | None) -> str:
    if not store_id:
        raise LoyaltyApiError(400, "Не указана точка продаж", parameter="retailStore")
    if store_id not in settings.moysklad_loyalty_store_id_list:
        raise LoyaltyApiError(403, "Точка продаж не подключена", parameter="retailStore")
    return store_id


async def _read_body(request: Request) -> dict[str, Any]:
    try:
        payload = await request.json()
    except Exception as exc:
        raise LoyaltyApiError(400, "Некорректное тело запроса") from exc
    if not isinstance(payload, dict):
        raise LoyaltyApiError(400, "Некорректное тело запроса")
    return payload


def _guard(request: Request) -> JSONResponse | None:
    if not _configured():
        return _not_found()
    try:
        _check_token(request)
    except LoyaltyApiError as exc:
        return _error(exc)
    return None


def _failed(db: Session, operation: str, exc: Exception) -> JSONResponse:
    db.rollback()
    log.error("loyalty %s failed: %s", operation, type(exc).__name__)
    return _error(LoyaltyApiError(503, "Сервис временно недоступен"))


async def _loyalty_payload(request: Request) -> dict[str, Any] | LoyaltyApiError | None:
    if not _configured():
        return None
    try:
        return await _read_body(request)
    except LoyaltyApiError as exc:
        return exc


def _body_or_error(body: dict[str, Any] | LoyaltyApiError | None) -> dict[str, Any] | JSONResponse:
    if isinstance(body, LoyaltyApiError):
        return _error(body)
    if not isinstance(body, dict):
        return _error(LoyaltyApiError(400, "Некорректное тело запроса"))
    return body


@router.post("/counterparty")
def create_counterparty(
    request: Request,
    db: Session = Depends(get_db),
    body: dict[str, Any] | LoyaltyApiError | None = Depends(_loyalty_payload),
):
    blocked = _guard(request)
    if blocked is not None:
        return blocked
    payload = _body_or_error(body)
    if isinstance(payload, JSONResponse):
        return payload
    try:
        _check_store(retail_store_id(payload))
        create_or_find_counterparty(db, payload)
        db.commit()
    except LoyaltyApiError as exc:
        db.rollback()
        return _error(exc)
    except Exception as exc:
        return _failed(db, "counterparty", exc)
    return Response(status_code=201)


@router.get("/counterparty")
def search_counterparty(request: Request):
    blocked = _guard(request)
    if blocked is not None:
        return blocked
    return _not_found()


@router.post("/counterparty/detail")
def counterparty_detail(
    request: Request,
    db: Session = Depends(get_db),
    body: dict[str, Any] | LoyaltyApiError | None = Depends(_loyalty_payload),
):
    blocked = _guard(request)
    if blocked is not None:
        return blocked
    payload = _body_or_error(body)
    if isinstance(payload, JSONResponse):
        return payload
    try:
        _check_store(retail_store_id(payload))
        result = counterparty_balance(db, payload)
        db.commit()
    except LoyaltyApiError as exc:
        db.rollback()
        return _error(exc)
    except Exception as exc:
        return _failed(db, "counterparty detail", exc)
    return result


@router.post("/counterparty/verify")
def verify_counterparty(request: Request):
    blocked = _guard(request)
    if blocked is not None:
        return blocked
    return _not_found()


@router.post("/retaildemand/recalc")
def recalc(
    request: Request,
    db: Session = Depends(get_db),
    body: dict[str, Any] | LoyaltyApiError | None = Depends(_loyalty_payload),
):
    blocked = _guard(request)
    if blocked is not None:
        return blocked
    payload = _body_or_error(body)
    if isinstance(payload, JSONResponse):
        return payload
    try:
        _check_store(retail_store_id(payload))
        result = recalc_sale(db, payload)
        db.commit()
    except LoyaltyApiError as exc:
        db.rollback()
        return _error(exc)
    except Exception as exc:
        return _failed(db, "recalc", exc)
    return result


@router.post("/retaildemand/verify")
def verify_demand(
    request: Request,
    db: Session = Depends(get_db),
    body: dict[str, Any] | LoyaltyApiError | None = Depends(_loyalty_payload),
):
    blocked = _guard(request)
    if blocked is not None:
        return blocked
    payload = _body_or_error(body)
    if isinstance(payload, JSONResponse):
        return payload
    try:
        _check_store(retail_store_id(payload))
        result = verify_spend(db, payload)
        db.commit()
    except LoyaltyApiError as exc:
        db.rollback()
        return _error(exc)
    except Exception as exc:
        return _failed(db, "verify", exc)
    return result


@router.post("/retaildemand")
def create_demand(
    request: Request,
    db: Session = Depends(get_db),
    body: dict[str, Any] | LoyaltyApiError | None = Depends(_loyalty_payload),
):
    blocked = _guard(request)
    if blocked is not None:
        return blocked
    payload = _body_or_error(body)
    if isinstance(payload, JSONResponse):
        return payload
    try:
        store_id = _check_store(retail_store_id(payload))
        apply_sale(db, payload, store_id)
        db.commit()
    except LoyaltyApiError as exc:
        db.rollback()
        return _error(exc)
    except Exception as exc:
        return _failed(db, "sale", exc)
    return Response(status_code=201)


@router.post("/retailsalesreturn")
def create_return(
    request: Request,
    db: Session = Depends(get_db),
    body: dict[str, Any] | LoyaltyApiError | None = Depends(_loyalty_payload),
):
    blocked = _guard(request)
    if blocked is not None:
        return blocked
    payload = _body_or_error(body)
    if isinstance(payload, JSONResponse):
        return payload
    try:
        store_id = _check_store(retail_store_id(payload))
        apply_return(db, payload, store_id)
        db.commit()
    except LoyaltyApiError as exc:
        db.rollback()
        return _error(exc)
    except Exception as exc:
        return _failed(db, "return", exc)
    return Response(status_code=201)


@router.get("/giftcard")
def get_giftcard(
    request: Request,
    name: str | None = None,
    retailStoreId: str | None = None,
    db: Session = Depends(get_db),
):
    blocked = _guard(request)
    if blocked is not None:
        return blocked
    try:
        _check_store(retailStoreId)
        if not (name or "").strip():
            raise LoyaltyApiError(400, "Укажите номер сертификата", parameter="name")
        payload = giftcard_lookup(db, name.strip())
        db.commit()
    except LoyaltyApiError as exc:
        db.rollback()
        return _error(exc)
    except Exception as exc:
        return _failed(db, "giftcard", exc)
    return payload
