"""Кошелёк лояльности через MCP закупок. Та же логика, что REST /loyalty.

Списания бонусов нет: calculate_bonus_check только считает чек.
Массовое начисление — ключ суперпользователя, dry_run по умолчанию.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.mcp_procurement.registry import (
    SCOPE_WRITE,
    ToolArgumentError,
    ToolPermissionError,
    check_limit,
    tool,
)
from app.models.mcp_api_key import OWNER_SUPERUSER
from app.config import settings
from app.services.loyalty import (
    SOURCE_MCP,
    LoyaltyError,
    account_detail,
    cancel_grant,
    get_account,
    get_account_by_phone,
    issue_batch,
    issue_grant,
    list_accounts,
    quote_account,
    update_account,
)
from app.services.loyalty_client_sync import run_client_sync
from app.services.mcp_keys import McpActor

_MAX_LIST = 200
_MAX_BATCH = 150

_RECIPIENT = {
    "type": "object",
    "properties": {
        "phone": {"type": "string", "description": "Телефон клиента"},
        "name": {"type": "string"},
        "last_name": {"type": "string"},
    },
    "required": ["phone"],
}


def _require_superuser_key(actor: McpActor) -> None:
    if actor.owner_role != OWNER_SUPERUSER:
        raise ToolPermissionError(
            "Это действие доступно только по ключу суперпользователя."
        )


def _run(db: Session, fn, *args, commit: bool = False, **kwargs):
    try:
        out = fn(db, *args, **kwargs)
        if commit:
            db.commit()
        return out
    except LoyaltyError as exc:
        db.rollback()
        raise ToolArgumentError(exc.message) from exc


def _jsonable(value):
    if isinstance(value, dict):
        return {key: _jsonable(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_jsonable(item) for item in value]
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


@tool(
    "list_bonus_accounts",
    "Список клиентов кошелька лояльности: телефон, имя, скидка, баланс действующих бонусов "
    "и ближайший срок. Только чтение. query ищет по телефону, имени и фамилии.",
    {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "Телефон, имя или фамилия"},
            "limit": {
                "type": "integer",
                "description": f"1–{_MAX_LIST}, по умолчанию 50",
            },
        },
    },
)
def list_bonus_accounts_tool(
    db: Session,
    actor: McpActor,
    query: str | None = None,
    limit: int | None = None,
) -> dict:
    del actor
    lim = check_limit(limit, _MAX_LIST)
    rows = _run(db, list_accounts, query=query, limit=lim)
    return {"shown": len(rows), "items": _jsonable(rows)}


@tool(
    "get_bonus_account",
    "Карточка клиента кошелька: скидка, начисления, журнал. Только чтение. "
    "Укажите account_id или phone.",
    {
        "type": "object",
        "properties": {
            "account_id": {"type": "string", "description": "ULID счёта"},
            "phone": {"type": "string", "description": "Телефон клиента"},
        },
    },
)
def get_bonus_account_tool(
    db: Session,
    actor: McpActor,
    account_id: str | None = None,
    phone: str | None = None,
) -> dict:
    del actor
    aid = (account_id or "").strip()
    tel = (phone or "").strip()
    if not aid and not tel:
        raise ToolArgumentError("Укажите account_id или phone")
    if aid:
        account = _run(db, get_account, aid)
    else:
        account = _run(db, get_account_by_phone, tel)
    return _jsonable(account_detail(account))


@tool(
    "calculate_bonus_check",
    "Расчёт чека: скидка клиента 5/10/15, потолок списания 50% суммы после скидки, "
    "сколько бонусов можно предложить и сколько к оплате. Только расчёт, бонусы не списываются. "
    "Если discount_percent не задан, берётся скидка карты.",
    {
        "type": "object",
        "properties": {
            "account_id": {"type": "string"},
            "phone": {"type": "string"},
            "list_amount": {"type": "number", "description": "Сумма чека в рублях"},
            "discount_percent": {
                "type": "integer",
                "description": "5, 10 или 15; если не задано — скидка карты",
            },
            "bonus_requested": {
                "type": "integer",
                "description": "Сколько бонусов хочет списать клиент, целые рубли",
            },
        },
        "required": ["list_amount"],
    },
)
def calculate_bonus_check_tool(
    db: Session,
    actor: McpActor,
    list_amount: float,
    account_id: str | None = None,
    phone: str | None = None,
    discount_percent: int | None = None,
    bonus_requested: int | None = None,
) -> dict:
    del actor
    aid = (account_id or "").strip()
    tel = (phone or "").strip()
    if not aid and not tel:
        raise ToolArgumentError("Укажите account_id или phone")
    if not aid:
        account = _run(db, get_account_by_phone, tel)
        aid = account.id
    payload = _run(
        db,
        quote_account,
        account_id=aid,
        list_amount=list_amount,
        discount_percent=discount_percent,
        bonus_requested=bonus_requested,
        discount_set=discount_percent is not None,
    )
    payload["note"] = "Это расчёт. Бонусы не списываются."
    return _jsonable(payload)


@tool(
    "issue_bonus",
    "Начислить бонусы клиенту. Требует ключ с правом записи. "
    "Если счёта нет, он создаётся по телефону. Срок по умолчанию 3 календарных месяца. "
    "SMS при начислении не отправляется.",
    {
        "type": "object",
        "properties": {
            "phone": {"type": "string"},
            "amount": {"type": "integer", "description": "Целые рубли, 1–100000"},
            "months": {"type": "integer", "description": "1–24, по умолчанию 3"},
            "campaign": {"type": "string"},
            "comment": {"type": "string"},
            "name": {"type": "string"},
            "last_name": {"type": "string"},
            "employee": {"type": "string", "description": "Кто оформил; по умолчанию «MCP»"},
        },
        "required": ["phone", "amount"],
    },
    scope=SCOPE_WRITE,
)
def issue_bonus_tool(
    db: Session,
    actor: McpActor,
    phone: str,
    amount: int,
    months: int | None = None,
    campaign: str | None = None,
    comment: str | None = None,
    name: str | None = None,
    last_name: str | None = None,
    employee: str | None = None,
) -> dict:
    del actor
    account, grant = _run(
        db,
        issue_grant,
        phone=phone,
        amount=amount,
        months=3 if months is None else months,
        campaign=campaign,
        comment=comment,
        name=name,
        last_name=last_name,
        employee=(employee or "MCP").strip(),
        source=SOURCE_MCP,
        commit=True,
    )
    detail = account_detail(get_account(db, account.id))
    return _jsonable({"account": detail, "grant_id": grant.id})


@tool(
    "set_client_discount",
    "Поставить скидку клиента: 5, 10, 15 или null (без скидки). "
    "Требует ключ с правом записи. Укажите account_id или phone.",
    {
        "type": "object",
        "properties": {
            "account_id": {"type": "string"},
            "phone": {"type": "string"},
            "discount_percent": {
                "type": "integer",
                "description": "5, 10, 15 или не передавать вместе с clear=true",
            },
            "clear": {
                "type": "boolean",
                "description": "true — снять скидку",
            },
            "name": {"type": "string"},
            "last_name": {"type": "string"},
        },
    },
    scope=SCOPE_WRITE,
)
def set_client_discount_tool(
    db: Session,
    actor: McpActor,
    account_id: str | None = None,
    phone: str | None = None,
    discount_percent: int | None = None,
    clear: bool | None = None,
    name: str | None = None,
    last_name: str | None = None,
) -> dict:
    del actor
    aid = (account_id or "").strip()
    tel = (phone or "").strip()
    if not aid and not tel:
        raise ToolArgumentError("Укажите account_id или phone")
    if not aid:
        account = _run(db, get_account_by_phone, tel)
        aid = account.id
    fields: set[str] = set()
    if clear:
        fields.add("discount_percent")
        discount_percent = None
    elif discount_percent is not None:
        fields.add("discount_percent")
    if name is not None:
        fields.add("name")
    if last_name is not None:
        fields.add("last_name")
    if not fields:
        raise ToolArgumentError("Укажите discount_percent, clear или имя")
    _run(
        db,
        update_account,
        aid,
        name=name,
        last_name=last_name,
        discount_percent=discount_percent,
        fields=fields,
        commit=True,
    )
    return _jsonable(account_detail(get_account(db, aid)))


@tool(
    "cancel_bonus_grant",
    "Отменить остаток начисления. Требует ключ с правом записи. Причина обязательна.",
    {
        "type": "object",
        "properties": {
            "grant_id": {"type": "string"},
            "reason": {"type": "string", "description": "Причина отмены остатка"},
            "employee": {"type": "string"},
        },
        "required": ["grant_id", "reason"],
    },
    scope=SCOPE_WRITE,
)
def cancel_bonus_grant_tool(
    db: Session,
    actor: McpActor,
    grant_id: str,
    reason: str,
    employee: str | None = None,
) -> dict:
    del actor
    grant = _run(
        db,
        cancel_grant,
        grant_id,
        reason=reason,
        employee=(employee or "MCP").strip(),
        commit=True,
    )
    account = get_account(db, grant.account_id)
    return _jsonable(account_detail(account))


@tool(
    "issue_bonuses_batch",
    "Массово начислить бонусы. Ключ суперпользователя и право записи. "
    "Кампания обязательна. Не больше 150 получателей. dry_run по умолчанию true — "
    "только проверка, без записи. Повтор той же кампании пропускается. "
    "SMS не отправляется.",
    {
        "type": "object",
        "properties": {
            "recipients": {
                "type": "array",
                "items": _RECIPIENT,
                "description": "Список получателей, до 150",
            },
            "amount": {"type": "integer", "description": "Целые рубли, 1–100000"},
            "campaign": {"type": "string", "description": "Обязательная кампания"},
            "months": {"type": "integer", "description": "1–24, по умолчанию 3"},
            "comment": {"type": "string"},
            "employee": {"type": "string"},
            "dry_run": {
                "type": "boolean",
                "description": "true — не записывать. По умолчанию true",
            },
        },
        "required": ["recipients", "amount", "campaign"],
    },
    scope=SCOPE_WRITE,
)
def issue_bonuses_batch_tool(
    db: Session,
    actor: McpActor,
    recipients: list,
    amount: int,
    campaign: str,
    months: int | None = None,
    comment: str | None = None,
    employee: str | None = None,
    dry_run: bool | None = None,
) -> dict:
    _require_superuser_key(actor)
    if not isinstance(recipients, list) or not recipients:
        raise ToolArgumentError("recipients — непустой массив")
    if len(recipients) > _MAX_BATCH:
        raise ToolArgumentError(f"Не больше {_MAX_BATCH} получателей за один вызов")
    dry = True if dry_run is None else bool(dry_run)
    payload = _run(
        db,
        issue_batch,
        recipients=recipients,
        amount=amount,
        campaign=campaign,
        months=3 if months is None else months,
        comment=comment,
        employee=(employee or "MCP").strip(),
        source=SOURCE_MCP,
        dry_run=dry,
        commit=not dry,
    )
    return _jsonable(payload)


@tool(
    "set_client_notes",
    "Записать пол и заметку клиента: предпочтения, размеры, комментарий. "
    "Заметку потом можно искать. Требует ключ с правом записи.",
    {
        "type": "object",
        "properties": {
            "account_id": {"type": "string"},
            "phone": {"type": "string"},
            "sex": {"type": "string", "description": "MALE, FEMALE или пусто"},
            "notes": {"type": "string", "description": "Характеристика и предпочтения, до 4000 символов"},
        },
    },
    scope=SCOPE_WRITE,
)
def set_client_notes_tool(
    db: Session,
    actor: McpActor,
    account_id: str | None = None,
    phone: str | None = None,
    sex: str | None = None,
    notes: str | None = None,
) -> dict:
    del actor
    aid = (account_id or "").strip()
    tel = (phone or "").strip()
    if not aid and not tel:
        raise ToolArgumentError("Укажите account_id или phone")
    if not aid:
        account = _run(db, get_account_by_phone, tel)
        aid = account.id
    fields: set[str] = set()
    if sex is not None:
        fields.add("sex")
    if notes is not None:
        fields.add("notes")
    if not fields:
        raise ToolArgumentError("Укажите sex или notes")
    _run(db, update_account, aid, sex=sex, notes=notes, fields=fields, commit=True)
    return _jsonable(account_detail(get_account(db, aid)))


@tool(
    "sync_loyalty_clients",
    "Забрать физлиц из МойСклад в кошелёк и обновить снимок покупок: марки, размеры, "
    "мужские и женские вещи. Ключ суперпользователя и право записи. Бонусы не начисляет.",
    {"type": "object", "properties": {}},
    scope=SCOPE_WRITE,
)
def sync_loyalty_clients_tool(db: Session, actor: McpActor) -> dict:
    _require_superuser_key(actor)
    if not settings.moysklad_configured:
        raise ToolArgumentError("Не задан MOYSKLAD_TOKEN")
    try:
        return _jsonable(run_client_sync(db, settings))
    except Exception as exc:
        db.rollback()
        raise ToolArgumentError("Не удалось синхронизировать клиентов") from exc

