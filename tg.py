"""Минимальный клиент Telegram Bot API на httpx."""

from __future__ import annotations

import logging
import os

import httpx

log = logging.getLogger("slides-bot")


def api_url(method: str) -> str:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    return f"https://api.telegram.org/bot{token}/{method}"


async def call(method: str, *, files: dict | None = None, **params) -> dict:
    if not os.environ.get("TELEGRAM_BOT_TOKEN", "").strip():
        raise RuntimeError("TELEGRAM_BOT_TOKEN не задан")
    data = {
        key: (value if isinstance(value, str) else str(value))
        for key, value in params.items()
        if value is not None
    }
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(120.0, connect=20.0)) as client:
            if files:
                resp = await client.post(api_url(method), data=data, files=files)
            else:
                resp = await client.post(api_url(method), json=params)
    except httpx.HTTPError as exc:
        log.warning("Telegram %s: сетевая ошибка %s", method, exc)
        return {"ok": False, "description": str(exc)}
    try:
        result = resp.json()
    except ValueError:
        result = {"ok": False, "description": resp.text[:200]}
    if not result.get("ok"):
        log.warning("Telegram %s: %s", method, result.get("description"))
    return result


async def send_message(chat_id: int, text: str) -> None:
    await call("sendMessage", chat_id=chat_id, text=text, disable_web_page_preview=True)


async def send_document(chat_id: int, filename: str, content: bytes, caption: str) -> None:
    await call(
        "sendDocument",
        chat_id=chat_id,
        caption=caption[:1000],
        files={"document": (filename, content, "application/octet-stream")},
    )


async def set_webhook(url: str, secret: str) -> dict:
    params = {
        "url": url,
        "allowed_updates": ["message"],
        "drop_pending_updates": True,
        "max_connections": 20,
    }
    if secret:
        params["secret_token"] = secret
    return await call("setWebhook", **params)
