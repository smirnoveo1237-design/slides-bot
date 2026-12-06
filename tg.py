"""Минимальный клиент Telegram Bot API на httpx."""

from __future__ import annotations

import json
import logging
import os

import httpx

log = logging.getLogger("slides-bot")


def api_url(method: str) -> str:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    return f"https://api.telegram.org/bot{token}/{method}"


def _flat(params: dict) -> dict[str, str]:
    data: dict[str, str] = {}
    for key, value in params.items():
        if value is None:
            continue
        data[key] = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return data


async def call(method: str, *, files: dict | None = None, **params) -> dict:
    if not os.environ.get("TELEGRAM_BOT_TOKEN", "").strip():
        raise RuntimeError("TELEGRAM_BOT_TOKEN не задан")
    # None надо выкидывать: Telegram отвечает 400 на "reply_markup": null.
    params = {key: value for key, value in params.items() if value is not None}
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(120.0, connect=20.0)) as client:
            if files:
                resp = await client.post(api_url(method), data=_flat(params), files=files)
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


async def send_message(chat_id: int, text: str, reply_markup: dict | None = None) -> None:
    await call(
        "sendMessage",
        chat_id=chat_id,
        text=text,
        disable_web_page_preview=True,
        reply_markup=reply_markup,
    )


async def edit_message(
    chat_id: int, message_id: int | None, text: str, reply_markup: dict | None = None
) -> None:
    if not message_id:
        await send_message(chat_id, text, reply_markup)
        return
    result = await call(
        "editMessageText",
        chat_id=chat_id,
        message_id=message_id,
        text=text,
        reply_markup=reply_markup,
    )
    if not result.get("ok"):
        await send_message(chat_id, text, reply_markup)


async def delete_message(chat_id: int, message_id: int | None) -> None:
    if message_id:
        await call("deleteMessage", chat_id=chat_id, message_id=message_id)


async def answer_callback(callback_query_id: str | None, text: str | None = None) -> None:
    if not callback_query_id:
        return
    await call("answerCallbackQuery", callback_query_id=callback_query_id, text=text)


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
        "allowed_updates": ["message", "callback_query"],
        # Не сбрасываем очередь: на free-тарифе контейнер просыпается ~50 с,
        # и апдейт, из-за которого он проснулся, иначе будет удалён.
        "drop_pending_updates": False,
        "max_connections": 20,
    }
    if secret:
        params["secret_token"] = secret
    return await call("setWebhook", **params)
