"""JSON-RPC диспетчер MCP закупок.

Отдельный сервер от MCP МойСклад: тот ходит во внешний товароучёт, этот
читает и меняет закупки самого проекта. Удаления в реестре нет.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from sqlalchemy.orm import Session

from app.mcp_procurement.registry import (
    ToolArgumentError,
    ToolPermissionError,
    call_tool,
    get_tool,
    list_tools,
)
from app.services.mcp_keys import McpActor

import app.mcp_procurement.a_client_tools  # noqa: F401,E402
import app.mcp_procurement.gift_certificate_tools  # noqa: F401,E402
import app.mcp_procurement.loyalty_tools  # noqa: F401,E402
import app.mcp_procurement.marketing_tools  # noqa: F401,E402
import app.mcp_procurement.modal_video_tools  # noqa: F401,E402
import app.mcp_procurement.ranking_eval_tools  # noqa: F401,E402
import app.mcp_procurement.staff_feedback_tools  # noqa: F401,E402
import app.mcp_procurement.tools  # noqa: F401,E402
import app.mcp_procurement.user_tools  # noqa: F401,E402
import app.mcp_procurement.weekly_insight_tools  # noqa: F401,E402

logger = logging.getLogger("app.mcp_procurement")

SUPPORTED_PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
PREFERRED_PROTOCOL_VERSION = SUPPORTED_PROTOCOL_VERSIONS[0]

SERVER_INFO = {"name": "antrasha-procurement", "version": "1.0.0"}

SERVER_INSTRUCTIONS = (
    "Закупки магазина Антраша: сезоны, бренды, заказы брендам, оплаты, поставки "
    "и курс EUR/RUB. Это данные самого проекта, не МойСклад. "
    "Суммы заказов, оплат и поставок — в евро. Курс на оплате и поставке "
    "фиксируется на дату документа; если его не передать, подставится курс из "
    "справочника на эту дату. "
    "Идентификаторы берите из list_seasons, list_brands и list_categories — "
    "по названиям фильтровать нельзя. "
    "Заказ один на пару сезон + бренд: муж и жен — строки внутри него. Строка — "
    "категория (пол берётся из неё) или пол без категории («без разбивки»). "
    "Сумма заказа равна сумме строк; без строк — общая сумма. Пол заказа "
    "(men, women, mixed) выводится из строк. Оплата и поставка требуют season_id "
    "и brand_id и сами привязываются к заказу этой пары; остатки заказа считаются "
    "по всем оплатам и поставкам пары. "
    "kind оплаты: prepayment (предоплата) или main (основная). "
    "Поставка с is_delivered=false ещё в пути и не уменьшает «осталось поставить». "
    "Периоды курса EUR не пересекаются; пустой valid_to значит «бессрочно». "
    "Сезон с is_order_plan=true — единственный сезон раздела «Для заказа». "
    "visibility сезона: previous (предыдущий), current (текущий) или next (следующий). "
    "Каждая роль только у одного сезона: новая отметка снимает её с другого. "
    "Дашборд и предоплаты PWA показывают current и next. "
    "Списки заказов, оплат и поставок в work фильтруются этими тремя ролями. "
    "is_primary устарел и дашборд его не читает. "
    "Удаления нет: сезон, бренд, заказ, оплату, поставку и курс можно только "
    "создать или изменить. Удаление — вручную в админке. "
    "Инструменты изменения видны, только если ключ выпущен с правом записи. "
    "Оценка ранжирования — только чтение: list_ranking_eval_submissions и "
    "get_ranking_eval_submission. Это сравнение порядка человека с порядком модели "
    "на эталонном наборе. В деталях — оба ранга, url фото, снимок настроек ленты, "
    "разброс эмбеддингов набора и вектор вкуса (swipe_updates и like/dislike по полу). "
    "Сырые векторы не отдаются. "
    "Спрос от продавцов — только ключ суперпользователя: "
    "list_staff_feedback (тексты, thread_id одной мысли, client_name клиента А; "
    "unlinked=true — без клиента) и get_staff_feedback_stats (активность). "
    "Склейка и привязка к клиенту — инструменты записи, они перечислены ниже. "
    "Текст свободный; сверяйте его со справочниками и закупками, а остатки и продажи "
    "смотрите в MCP МойСклад. "
    "Недельные отчёты по МойСклад — только чтение и только по ключу суперпользователя: "
    "list_weekly_reports и get_weekly_report (разделы «В общем», «За неделю», «Динамика», "
    "«Предложения» и метрики; клиенты на контроле с телефонами — только include_watchlist). "
    "Отчёт строится в понедельник утром или кнопкой в админке «Неделя». "
    "Клиенты А на контроле — только ключ суперпользователя. "
    "Чтение: list_a_clients и get_a_client (снимок из недель, сотрудники, история недель, комментарии), "
    "list_active_a_clients (действующие А: новые и старые к прошлой неделе, динамика в процентах, "
    "размеры, марки, средний чек; срез пишется в понедельник). "
    "Запись, если у ключа есть право менять данные: sync_a_clients (собрать из недель и разобрать комментарии), "
    "add_a_client_caretaker и dismiss_a_client_caretaker (несколько сотрудников у одного клиента). "
    "Спрос: list_staff_feedback (unlinked=true — без клиента, client_id — сообщения одного клиента, "
    "общий thread_id — одна мысль) и get_staff_feedback_stats. "
    "Запись по спросу: merge_staff_feedback, split_staff_feedback, set_staff_feedback_client "
    "(client_id=null отвязывает). Ручная привязка и снятый сотрудник следующим разбором не затираются. "
    "Подарочные сертификаты — list_gift_certificates, get_gift_certificate (чтение); "
    "create_gift_certificate, create_gift_certificates_batch, update_gift_certificate, "
    "send_gift_certificate_share_sms, send_marketing_sms_batch (запись; маркетинговые SMS — "
    "только ключ суперпользователя). Логика та же, что REST /gift-certificates. "
    "Срок: period_days (например 30) → не бессрочный; nominal в рублях. "
    "kind обязателен при выпуске: paid или marketing. "
    "Массовая выдача VIP: recipients [{phone, name?, last_name?}], nominal=5000, "
    "period_days=30, send_share_sms по желанию. "
    "Кошелёк лояльности — list_bonus_accounts, get_bonus_account, calculate_bonus_check "
    "(чтение); issue_bonus, set_client_discount, set_client_notes, cancel_bonus_grant (запись); "
    "sync_loyalty_clients и issue_bonuses_batch (запись и только ключ суперпользователя). "
    "sync_loyalty_clients забирает физлиц из МойСклад и обновляет марки, размеры и пол покупок. "
    "issue_bonuses_batch: кампания обязательна, dry_run по умолчанию true, до 150 получателей. "
    "Суммы бонусов — целые рубли. "
    "Скидка клиента 5, 10 или 15. calculate_bonus_check только считает чек: бонусы "
    "не списываются. SMS при начислении нет. Удаления нет. "
    "Пользователи приложения (только ключ суперпользователя, без создания/редактирования): "
    "list_app_users (неактивные, по телефону, по имени), get_app_user (свайпы, вкус, push, "
    "ближайшие фото коллекции, сертификаты, заявки), lookup_app_users_by_phones, "
    "list_fitting_requests. "
    "Маркетинг PWA (баннеры и акция сертификата): get_welcome_gift_settings, "
    "update_welcome_gift_settings; list/get/create/update promo_banners и "
    "upload_promo_banner_image; list/get/create/update hero_banners и "
    "upload_hero_banner_image. Текст промо поддерживает **жирный**. "
    "Картинки — base64 в upload_* или файл в админке «Реклама». Удаление баннеров "
    "только в админке. "
    "Modal video (/watch/slug): list_modal_videos, get_modal_video, get_modal_video_by_slug; "
    "create_modal_video, update_modal_video, upload_modal_video_file, "
    "upload_modal_video_poster. Видео до 80 МБ base64; hero: link_url /watch/{slug}. "
    "Удаление роликов — только в админке."
)

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602


def _result(request_id: Any, result: dict) -> dict:
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def error_response(request_id: Any, code: int, message: str) -> dict:
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "error": {"code": code, "message": message},
    }


def _text_content(payload: Any, is_error: bool = False) -> dict:
    text = (
        payload
        if isinstance(payload, str)
        else json.dumps(payload, ensure_ascii=False, default=str, indent=2)
    )
    return {"content": [{"type": "text", "text": text}], "isError": is_error}


def _negotiate_version(requested: Any) -> str:
    if isinstance(requested, str) and requested in SUPPORTED_PROTOCOL_VERSIONS:
        return requested
    return PREFERRED_PROTOCOL_VERSION


def handle_message(
    message: Any,
    db: Session,
    actor: McpActor,
) -> dict | None:
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return error_response(None, INVALID_REQUEST, "Expected a JSON-RPC 2.0 message")

    method = message.get("method")
    request_id = message.get("id")
    params = message.get("params") or {}
    is_notification = "id" not in message

    if not isinstance(method, str):
        return None if is_notification else error_response(
            request_id, INVALID_REQUEST, "Missing method"
        )

    if method.startswith("notifications/"):
        return None

    if method == "initialize":
        return _result(
            request_id,
            {
                "protocolVersion": _negotiate_version(params.get("protocolVersion")),
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": SERVER_INFO,
                "instructions": SERVER_INSTRUCTIONS,
            },
        )

    if method == "ping":
        return _result(request_id, {})

    if method == "tools/list":
        return _result(request_id, {"tools": list_tools(actor.scope)})

    if method == "tools/call":
        return _handle_tool_call(request_id, params, db, actor)

    return error_response(request_id, METHOD_NOT_FOUND, f"Unknown method: {method}")


def _handle_tool_call(
    request_id: Any,
    params: dict,
    db: Session,
    actor: McpActor,
) -> dict:
    name = params.get("name")
    arguments = params.get("arguments") or {}

    if not isinstance(name, str):
        return error_response(request_id, INVALID_PARAMS, "Missing tool name")
    if not isinstance(arguments, dict):
        return error_response(request_id, INVALID_PARAMS, "arguments must be an object")

    item = get_tool(name)
    if item is None:
        return error_response(request_id, INVALID_PARAMS, f"Unknown tool: {name}")

    try:
        payload = call_tool(item, db, actor, arguments)
    except (ToolArgumentError, ToolPermissionError) as exc:
        db.rollback()
        return _result(request_id, _text_content(str(exc), is_error=True))
    except Exception:
        db.rollback()
        logger.exception("MCP procurement: tool %s failed", name)
        return _result(
            request_id,
            _text_content(
                f"Инструмент {name} завершился с ошибкой. Подробности в логах сервера.",
                is_error=True,
            ),
        )

    return _result(request_id, _text_content(payload))
