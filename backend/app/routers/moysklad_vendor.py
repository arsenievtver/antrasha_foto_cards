"""Vendor API решения МойСклад и окно настройки лояльности."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from sqlalchemy.orm import Session

from app.database import get_db
from app.services.moysklad_vendor import (
    VendorAuthError,
    VendorError,
    activate_app,
    app_status,
    connect_loyalty,
    deactivate_app,
    iframe_state,
    vendor_configured,
    verify_incoming_jwt,
)

log = logging.getLogger("app.moysklad_vendor")

router = APIRouter(tags=["moysklad-vendor"])

IFRAME_HTML = """<!DOCTYPE html>
<html lang="ru">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>ANTRASHA — лояльность</title>
  <script src="https://apps-api.moysklad.ru/js/ns/appstore/app/v1/moysklad-iframe-expand-3.js"></script>
  <style>
    body { font-family: Georgia, serif; margin: 32px; color: #1b1b1b; background: #f7f4ef; }
    h1 { font-weight: 500; font-size: 28px; margin: 0 0 12px; }
    p { line-height: 1.45; max-width: 40rem; }
    button { background: #1b1b1b; color: #fff; border: 0; padding: 10px 16px; cursor: pointer; }
    button:disabled { opacity: .5; cursor: default; }
    .muted { color: #666; }
    .error { color: #8a1f1f; }
  </style>
</head>
<body>
  <h1>ANTRASHA</h1>
  <p>Скидка и бонусы считаются в приложении бутика. Поиск покупателя остаётся в МойСклад.</p>
  <p id="state" class="muted">Загрузка…</p>
  <p id="error" class="error"></p>
  <p><button id="connect" type="button" disabled>Подключить кассу</button></p>
  <script>
    const params = new URLSearchParams(location.search);
    const contextKey = params.get("contextKey") || "";
    const stateEl = document.getElementById("state");
    const errorEl = document.getElementById("error");
    const button = document.getElementById("connect");

    async function load() {
      errorEl.textContent = "";
      const query = contextKey ? ("?contextKey=" + encodeURIComponent(contextKey)) : "";
      const response = await fetch("iframe/state" + query);
      const data = await response.json();
      if (!data.configured) {
        stateEl.textContent = "Решение ещё не настроено на сервере.";
        return;
      }
      if (!data.loyalty_ready) {
        stateEl.textContent = "Касса пока выключена: на сервере нет токена лояльности или точки продаж.";
        return;
      }
      if (data.connected) {
        stateEl.textContent = "Касса подключена. Включение и выключение — в МойСклад: CRM → Скидки.";
        button.disabled = true;
        return;
      }
      stateEl.textContent = data.admin
        ? "Можно передать кассе адрес программы и ключ доступа."
        : "Подключить кассу может администратор аккаунта.";
      button.disabled = !data.admin || !contextKey;
    }

    button.addEventListener("click", async () => {
      button.disabled = true;
      errorEl.textContent = "";
      try {
        const response = await fetch("iframe/connect", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ contextKey }),
        });
        const data = await response.json();
        if (!response.ok) {
          throw new Error(data.detail || "Не удалось подключить кассу");
        }
        await load();
      } catch (err) {
        errorEl.textContent = err.message || "Не удалось подключить кассу";
        button.disabled = false;
      }
    });

    load().catch(() => {
      stateEl.textContent = "";
      errorEl.textContent = "Не удалось открыть настройки.";
    });
  </script>
</body>
</html>
"""


def _auth(db: Session, request: Request) -> JSONResponse | None:
    if not vendor_configured():
        return JSONResponse(status_code=404, content={"detail": "Not Found"})
    try:
        verify_incoming_jwt(db, request.headers.get("Authorization"))
        db.commit()
    except VendorAuthError:
        db.rollback()
        return JSONResponse(status_code=401, content={"detail": "Unauthorized"})
    return None


@router.put("/moysklad/vendor/1.0/apps/{app_id}/{account_id}")
async def vendor_activate(app_id: str, account_id: str, request: Request, db: Session = Depends(get_db)):
    blocked = _auth(db, request)
    if blocked is not None:
        return blocked
    try:
        body = await request.json()
    except Exception:
        return JSONResponse(status_code=400, content={"detail": "Invalid JSON"})
    if not isinstance(body, dict):
        return JSONResponse(status_code=400, content={"detail": "Invalid JSON"})
    try:
        status = activate_app(db, app_id, account_id, body)
        db.commit()
    except VendorError as exc:
        db.rollback()
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.message})
    except Exception:
        db.rollback()
        log.exception("vendor activate failed")
        return JSONResponse(status_code=500, content={"detail": "Activation failed"})
    return {"status": status}


@router.delete("/moysklad/vendor/1.0/apps/{app_id}/{account_id}")
async def vendor_deactivate(app_id: str, account_id: str, request: Request, db: Session = Depends(get_db)):
    blocked = _auth(db, request)
    if blocked is not None:
        return blocked
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    try:
        code = deactivate_app(db, app_id, account_id, body)
        db.commit()
    except VendorError as exc:
        db.rollback()
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.message})
    except Exception:
        db.rollback()
        log.exception("vendor deactivate failed")
        return JSONResponse(status_code=500, content={"detail": "Deactivation failed"})
    if code == 204:
        return Response(status_code=204)
    return Response(status_code=200)


@router.get("/moysklad/vendor/1.0/apps/{app_id}/{account_id}")
def vendor_status(app_id: str, account_id: str, request: Request, db: Session = Depends(get_db)):
    blocked = _auth(db, request)
    if blocked is not None:
        return blocked
    status = app_status(db, app_id, account_id)
    if status is None:
        return JSONResponse(status_code=404, content={"detail": "Not Found"})
    return {"status": status}


@router.get("/moysklad/vendor/iframe", response_class=HTMLResponse)
def vendor_iframe() -> HTMLResponse:
    return HTMLResponse(IFRAME_HTML)


@router.get("/moysklad/vendor/iframe/state")
def vendor_iframe_state(contextKey: str | None = None, db: Session = Depends(get_db)) -> dict[str, Any]:
    try:
        return iframe_state(db, contextKey)
    except VendorError as exc:
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.message})


@router.post("/moysklad/vendor/iframe/connect")
async def vendor_iframe_connect(request: Request, db: Session = Depends(get_db)):
    try:
        body = await request.json()
    except Exception:
        return JSONResponse(status_code=400, content={"detail": "Некорректный запрос"})
    context_key = ""
    if isinstance(body, dict):
        context_key = str(body.get("contextKey") or "")
    try:
        payload = connect_loyalty(db, context_key)
        db.commit()
        return payload
    except VendorError as exc:
        db.rollback()
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.message})
    except Exception:
        db.rollback()
        log.exception("vendor loyalty connect failed")
        return JSONResponse(status_code=500, content={"detail": "Не удалось подключить кассу"})
