"""Решение МойСклад: JWT Vendor API, установка и передача настроек лояльности."""

from __future__ import annotations

import logging
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import requests
from jose import JWTError, jwt
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import settings
from app.models.moysklad_vendor import MoyskladVendorInstall, MoyskladVendorJwt
from app.services.gift_certificates import new_ulid

log = logging.getLogger("app.moysklad_vendor")

VENDOR_API = "https://apps-api.moysklad.ru/api/vendor/1.0"
LOYALTY_PATH = "/api/moysklad/loyalty/1.0"


class VendorAuthError(Exception):
    pass


class VendorError(Exception):
    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def vendor_configured() -> bool:
    return bool(
        str(settings.moysklad_vendor_app_id or "").strip()
        and str(settings.moysklad_vendor_app_uid or "").strip()
        and str(settings.moysklad_vendor_secret_key or "").strip()
    )


def public_origin() -> str:
    return str(settings.moysklad_vendor_public_origin or "https://giftcard.antrasha.ru").rstrip("/")


def loyalty_provider_url() -> str:
    return f"{public_origin()}{LOYALTY_PATH}"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def verify_incoming_jwt(db: Session, authorization: str | None) -> None:
    secret = str(settings.moysklad_vendor_secret_key or "").strip()
    if not secret:
        raise VendorAuthError("Решение не настроено")
    header = (authorization or "").strip()
    if not header.startswith("Bearer "):
        raise VendorAuthError("Нет токена")
    token = header[7:].strip()
    try:
        payload = jwt.decode(token, secret, algorithms=["HS256"])
    except JWTError as exc:
        raise VendorAuthError("Недействительный токен") from exc
    jti = str(payload.get("jti") or "").strip()
    exp = payload.get("exp")
    iat = payload.get("iat")
    if not jti or exp is None or iat is None:
        raise VendorAuthError("Недействительный токен")
    now = _now()
    db.execute(delete(MoyskladVendorJwt).where(MoyskladVendorJwt.expires_at < now))
    existing = db.get(MoyskladVendorJwt, jti)
    if existing is not None:
        raise VendorAuthError("Токен уже использован")
    db.add(MoyskladVendorJwt(jti=jti[:128], expires_at=datetime.fromtimestamp(int(exp), tz=timezone.utc)))
    db.flush()


def outgoing_jwt() -> str:
    secret = str(settings.moysklad_vendor_secret_key or "").strip()
    app_uid = str(settings.moysklad_vendor_app_uid or "").strip()
    if not secret or not app_uid:
        raise VendorError("Решение МойСклад не настроено", 503)
    now = int(time.time())
    return jwt.encode(
        {"sub": app_uid, "iat": now, "exp": now + 300, "jti": secrets.token_hex(16)},
        secret,
        algorithm="HS256",
    )


def _vendor_request(method: str, path: str, body: dict | None = None) -> requests.Response:
    headers = {
        "Authorization": f"Bearer {outgoing_jwt()}",
        "Accept": "application/json",
        "Accept-Encoding": "gzip",
    }
    if body is not None:
        headers["Content-Type"] = "application/json"
    return requests.request(
        method,
        f"{VENDOR_API}{path}",
        headers=headers,
        json=body,
        timeout=10,
    )


def _access_token(body: dict) -> str | None:
    access = body.get("access")
    if not isinstance(access, list):
        return None
    for item in access:
        if isinstance(item, dict) and item.get("access_token"):
            return str(item.get("access_token"))
    return None


def get_install(db: Session, app_id: str, account_id: str) -> MoyskladVendorInstall | None:
    return db.scalar(
        select(MoyskladVendorInstall).where(
            MoyskladVendorInstall.app_id == app_id,
            MoyskladVendorInstall.account_id == account_id,
        )
    )


def activate_app(db: Session, app_id: str, account_id: str, body: dict) -> str:
    expected = str(settings.moysklad_vendor_app_id or "").strip()
    if expected and app_id != expected:
        raise VendorError("Неизвестное решение", 400)
    cause = str(body.get("cause") or "")
    if cause not in {"Install", "Resume", "TariffChanged", "Autoprolongation"}:
        raise VendorError("Некорректная активация", 400)
    row = get_install(db, app_id, account_id)
    if row is None:
        row = MoyskladVendorInstall(
            id=new_ulid(),
            app_id=app_id,
            account_id=account_id,
            status="SettingsRequired",
        )
        db.add(row)
    token = _access_token(body)
    if token:
        row.access_token = token
    row.app_uid = str(body.get("appUid") or row.app_uid or "") or None
    row.account_name = str(body.get("accountName") or row.account_name or "") or None
    if cause == "Install":
        row.loyalty_connected_at = None
        row.status = "SettingsRequired"
    elif cause == "Resume":
        row.status = "Activated" if row.loyalty_connected_at else "SettingsRequired"
    elif row.status in {"Suspended", "Uninstalled"}:
        row.status = "Activated" if row.loyalty_connected_at else "SettingsRequired"
    row.updated_at = _now()
    db.flush()
    return row.status if row.status in {"SettingsRequired", "Activated"} else "SettingsRequired"


def deactivate_app(db: Session, app_id: str, account_id: str, body: dict) -> int:
    cause = str(body.get("cause") or "")
    if cause not in {"Uninstall", "Suspend"}:
        raise VendorError("Некорректная деактивация", 400)
    row = get_install(db, app_id, account_id)
    if row is None or row.status == "Uninstalled":
        return 204
    if cause == "Suspend":
        if row.status == "Suspended":
            return 204
        row.status = "Suspended"
        row.access_token = None
    else:
        row.status = "Uninstalled"
        row.access_token = None
        row.loyalty_connected_at = None
    row.updated_at = _now()
    db.flush()
    return 200


def app_status(db: Session, app_id: str, account_id: str) -> str | None:
    row = get_install(db, app_id, account_id)
    if row is None or row.status in {"Uninstalled", "Suspended"}:
        return None
    if row.status in {"SettingsRequired", "Activated"}:
        return row.status
    return "SettingsRequired"


def fetch_user_context(context_key: str) -> dict[str, Any]:
    key = (context_key or "").strip()
    if not key:
        raise VendorError("Нет ключа окна МойСклад", 400)
    response = _vendor_request("POST", f"/context/{key}")
    if response.status_code != 200:
        raise VendorError("Не удалось открыть окно решения", 403)
    payload = response.json()
    if not isinstance(payload, dict):
        raise VendorError("Не удалось открыть окно решения", 403)
    return payload


def context_is_admin(payload: dict[str, Any]) -> bool:
    permissions = payload.get("permissions") if isinstance(payload.get("permissions"), dict) else {}
    admin = permissions.get("admin") if isinstance(permissions.get("admin"), dict) else {}
    return str(admin.get("view") or "") == "ALL"


def connect_loyalty(db: Session, context_key: str) -> dict[str, Any]:
    if not settings.moysklad_loyalty_configured:
        raise VendorError("На сервере ещё не заданы токен лояльности и точка продаж", 503)
    context = fetch_user_context(context_key)
    if not context_is_admin(context):
        raise VendorError("Подключить кассу может только администратор", 403)
    account_id = str(context.get("accountId") or "").strip()
    app_id = str(settings.moysklad_vendor_app_id or "").strip()
    if not account_id or not app_id:
        raise VendorError("Не удалось определить аккаунт", 400)
    row = get_install(db, app_id, account_id)
    if row is None or row.status in {"Uninstalled", "Suspended"}:
        raise VendorError("Решение не установлено", 400)
    token = str(settings.moysklad_loyalty_token or "").strip()
    response = _vendor_request(
        "PUT",
        f"/apps/{app_id}/{account_id}/loyalty",
        {"url": loyalty_provider_url(), "token": token, "externalSearch": False},
    )
    if response.status_code != 200:
        log.warning("loyalty settings rejected: %s", response.status_code)
        raise VendorError("МойСклад не принял настройки лояльности", 502)
    row.loyalty_connected_at = _now()
    row.status = "Activated"
    row.updated_at = _now()
    db.flush()
    status_response = _vendor_request(
        "PUT",
        f"/apps/{app_id}/{account_id}/status",
        {"status": "Activated"},
    )
    if status_response.status_code not in {200, 409}:
        log.warning("vendor status update failed: %s", status_response.status_code)
    return {
        "status": row.status,
        "loyalty_url": loyalty_provider_url(),
        "store_ids": settings.moysklad_loyalty_store_id_list,
    }


def iframe_state(db: Session, context_key: str | None) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "configured": vendor_configured(),
        "loyalty_ready": settings.moysklad_loyalty_configured,
        "loyalty_url": loyalty_provider_url(),
        "store_ids": settings.moysklad_loyalty_store_id_list,
        "status": None,
        "account_name": None,
        "admin": False,
        "connected": False,
    }
    if not context_key or not vendor_configured():
        return payload
    context = fetch_user_context(context_key)
    payload["admin"] = context_is_admin(context)
    account_id = str(context.get("accountId") or "").strip()
    app_id = str(settings.moysklad_vendor_app_id or "").strip()
    row = get_install(db, app_id, account_id) if account_id and app_id else None
    if row is not None:
        payload["status"] = row.status
        payload["account_name"] = row.account_name
        payload["connected"] = bool(row.loyalty_connected_at)
    return payload
