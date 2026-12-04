"""Telegram-бот: тема -> презентация (.pptx + .pdf).

FastAPI + вебхук Telegram. Бот сам регистрирует вебхук при старте по PUBLIC_URL.
Все ключи — только в переменных окружения.
"""

from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager

from fastapi import BackgroundTasks, FastAPI, Request, Response
from fastapi.responses import JSONResponse

import tg
from fetch_fonts import ensure_fonts
from layout import ensure_pdf_fonts
from llm import DeckError, generate_deck
from render_pdf import build_pdf
from render_pptx import build_pptx
from texts import TEXTS, parse_slide_count, slugify, texts_for

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s [%(name)s] %(message)s")
log = logging.getLogger("slides-bot")

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
WEBHOOK_SECRET = os.environ.get("TELEGRAM_WEBHOOK_SECRET", "").strip()
# Render сам задаёт RENDER_EXTERNAL_URL — тогда PUBLIC_URL можно не указывать вручную.
PUBLIC_URL = (
    os.environ.get("PUBLIC_URL") or os.environ.get("RENDER_EXTERNAL_URL") or ""
).strip().rstrip("/")
MAX_TOPIC_CHARS = 1500


async def handle_topic(chat_id: int, topic: str) -> None:
    """Полный цикл: тема -> структура -> .pptx + .pdf -> два файла в чат."""
    t = texts_for(topic)
    try:
        await tg.call("sendChatAction", chat_id=chat_id, action="typing")
        await tg.send_message(chat_id, t["working"].format(n=parse_slide_count(topic)))
        deck = await generate_deck(topic[:MAX_TOPIC_CHARS], parse_slide_count(topic))

        await tg.call("sendChatAction", chat_id=chat_id, action="upload_document")
        pptx_bytes = await asyncio.to_thread(build_pptx, deck)
        pdf_bytes = await asyncio.to_thread(build_pdf, deck)

        base = slugify(deck["title"])
        await tg.send_document(
            chat_id,
            f"{base}.pptx",
            pptx_bytes,
            t["caption"].format(title=deck["title"], n=len(deck["slides"]) + 1),
        )
        await tg.send_document(chat_id, f"{base}.pdf", pdf_bytes, t["pdf_caption"])
    except Exception as exc:
        log.exception("Не удалось собрать презентацию")
        detail = str(exc) if isinstance(exc, DeckError) else f"{type(exc).__name__}: {exc}"
        await tg.send_message(chat_id, t["error"].format(err=detail[:300]))


def webhook_url() -> str:
    if not PUBLIC_URL:
        return ""
    if WEBHOOK_SECRET:
        return f"{PUBLIC_URL}/webhook/{WEBHOOK_SECRET}"
    return f"{PUBLIC_URL}/webhook"


async def register_webhook() -> None:
    if not TELEGRAM_TOKEN:
        log.warning("TELEGRAM_BOT_TOKEN не задан — вебхук не регистрирую")
        return
    if not PUBLIC_URL:
        log.warning("PUBLIC_URL не задан — вебхук не регистрирую")
        return
    result = await tg.set_webhook(webhook_url(), WEBHOOK_SECRET)
    if result.get("ok"):
        log.info("Вебхук зарегистрирован: %s", webhook_url())
    else:
        log.error("Не удалось зарегистрировать вебхук: %s", result.get("description"))


@asynccontextmanager
async def lifespan(app: FastAPI):
    log.info("Запуск бота. PUBLIC_URL=%s", PUBLIC_URL or "(не задан)")
    if ensure_fonts(quiet=True) and ensure_pdf_fonts():
        log.info("Шрифты DejaVu на месте — кириллица в PDF корректна")
    else:
        log.error("Шрифты DejaVu не найдены: кириллица в PDF будет битой")
    try:
        await register_webhook()
    except Exception:
        log.exception("Ошибка регистрации вебхука")
    yield


app = FastAPI(title="Slides Bot", lifespan=lifespan)


@app.get("/")
async def root() -> dict:
    return {"service": "slides-bot", "status": "ok"}


@app.get("/health")
async def health() -> dict:
    return {"status": "ok"}


@app.get("/status")
async def status() -> JSONResponse:
    info = await tg.call("getWebhookInfo") if TELEGRAM_TOKEN else {"ok": False}
    return JSONResponse(
        {
            "bot_token_configured": bool(TELEGRAM_TOKEN),
            "public_url": PUBLIC_URL or None,
            "webhook_info": info.get("result") if info.get("ok") else None,
        }
    )


@app.post("/webhook")
@app.post("/webhook/{secret}")
async def webhook(request: Request, background: BackgroundTasks, secret: str | None = None) -> Response:
    if WEBHOOK_SECRET:
        header = request.headers.get("x-telegram-bot-api-secret-token", "")
        if secret != WEBHOOK_SECRET or header != WEBHOOK_SECRET:
            return Response(status_code=403)

    try:
        update = await request.json()
    except ValueError:
        return Response(status_code=400)

    message = update.get("message") or update.get("edited_message") or {}
    chat_id = (message.get("chat") or {}).get("id")
    text = (message.get("text") or message.get("caption") or "").strip()
    if not chat_id:
        return Response(status_code=200)

    if text.startswith("/"):
        command = text.split()[0].split("@")[0]
        if command in ("/start", "/help"):
            background.add_task(tg.send_message, chat_id, TEXTS["ru"]["start"])
        elif command == "/status":
            background.add_task(tg.send_message, chat_id, "Бот работает. Пришли тему презентации.")
        return Response(status_code=200)

    if not text:
        background.add_task(tg.send_message, chat_id, TEXTS["ru"]["empty"])
        return Response(status_code=200)

    background.add_task(handle_topic, chat_id, text[:MAX_TOPIC_CHARS])
    return Response(status_code=200)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("bot:app", host="0.0.0.0", port=int(os.environ.get("PORT", "8000")), log_level="info")
