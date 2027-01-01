"""Минимальный вызов ASGI без httpx и TestClient."""

from __future__ import annotations

import asyncio
import json
from typing import Any
from urllib.parse import urlencode


def asgi_request(
    app,
    method: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
    json_body: Any = None,
    query: dict[str, Any] | None = None,
) -> tuple[int, Any]:
    query_string = urlencode(
        {key: value for key, value in (query or {}).items() if value is not None}
    ).encode()
    body = b"" if json_body is None else json.dumps(json_body).encode()
    header_list = [(b"host", b"test")]
    if json_body is not None:
        header_list.append((b"content-type", b"application/json"))
        header_list.append((b"content-length", str(len(body)).encode()))
    for key, value in (headers or {}).items():
        header_list.append((key.lower().encode(), value.encode()))

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method.upper(),
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": query_string,
        "headers": header_list,
        "client": ("test", 50000),
        "server": ("test", 80),
    }

    status_code = 500
    chunks: list[bytes] = []
    sent = False

    async def receive():
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.disconnect"}

    async def send(message):
        nonlocal status_code
        if message["type"] == "http.response.start":
            status_code = message["status"]
        elif message["type"] == "http.response.body":
            chunks.append(message.get("body") or b"")

    async def run():
        await app(scope, receive, send)

    asyncio.run(run())
    raw = b"".join(chunks)
    if not raw:
        return status_code, None
    try:
        return status_code, json.loads(raw.decode())
    except ValueError:
        return status_code, raw.decode()
