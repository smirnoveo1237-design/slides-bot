"""Telegram-бот: тема -> презентация (.pptx + .pdf) или доклад (.docx + .pdf).

FastAPI + вебхук Telegram. Бот сам регистрирует вебхук при старте по PUBLIC_URL.
Режим выбирает пользователь кнопкой: презентация (с картинками или без) или доклад.
Все ключи — только в переменных окружения.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
import uuid
from collections import OrderedDict
from contextlib import asynccontextmanager

from fastapi import BackgroundTasks, FastAPI, Request, Response
from fastapi.responses import JSONResponse

import tg
from fetch_fonts import ensure_fonts
from images import attach_images
from layout import ensure_pdf_fonts
from llm import DeckError, generate_deck, generate_report, report_word_count
from render_docx import build_docx
from render_pdf import build_pdf, build_report_pdf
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

# Темы, ожидающие выбора формата: id -> (chat_id, тема, время).
PENDING: OrderedDict[str, tuple[int, str, float]] = OrderedDict()
PENDING_TTL = 3600
MAX_PENDING = 500


def remember(chat_id: int, topic: str) -> str:
    session_id = uuid.uuid4().hex[:12]
    PENDING[session_id] = (chat_id, topic, time.time())
    while len(PENDING) > MAX_PENDING:
        PENDING.popitem(last=False)
    return session_id


def recall(session_id: str) -> tuple[int, str] | None:
    item = PENDING.pop(session_id, None)
    if not item:
        return None
    chat_id, topic, created = item
    if time.time() - created > PENDING_TTL:
        return None
    return chat_id, topic


def choice_keyboard(topic: str, session_id: str) -> dict:
    t = texts_for(topic)
    return {
        "inline_keyboard": [
            [
                {"text": t["btn_images"], "callback_data": f"deck:img:{session_id}"},
                {"text": t["btn_text"], "callback_data": f"deck:txt:{session_id}"},
            ],
            [{"text": t["btn_report"], "callback_data": f"deck:doc:{session_id}"}],
        ]
    }


def describe_error(exc: Exception) -> str:
    return str(exc) if isinstance(exc, DeckError) else f"{type(exc).__name__}: {exc}"


async def handle_topic(chat_id: int, topic: str, with_images: bool = False) -> None:
    """Полный цикл: тема -> структура -> (картинки) -> .pptx + .pdf -> два файла в чат."""
    t = texts_for(topic)
    slides = parse_slide_count(topic)
    try:
        await tg.call("sendChatAction", chat_id=chat_id, action="typing")
        await tg.send_message(chat_id, t["working_images" if with_images else "working"].format(n=slides))
        deck = await generate_deck(topic[:MAX_TOPIC_CHARS], slides, want_images=with_images)

        images_got = 0
        if with_images:
            await tg.call("sendChatAction", chat_id=chat_id, action="upload_photo")
            images_got = await attach_images(deck, topic)

        await tg.call("sendChatAction", chat_id=chat_id, action="upload_document")
        pptx_bytes = await asyncio.to_thread(build_pptx, deck)
        pdf_bytes = await asyncio.to_thread(build_pdf, deck)

        base = slugify(deck["title"])
        if with_images and images_got:
            caption = t["caption_images"].format(
                title=deck["title"], n=len(deck["slides"]) + 1, images=images_got
            )
        else:
            caption = t["caption"].format(title=deck["title"], n=len(deck["slides"]) + 1)
            if with_images:
                caption += t["images_failed"]
        await tg.send_document(chat_id, f"{base}.pptx", pptx_bytes, caption)
        await tg.send_document(chat_id, f"{base}.pdf", pdf_bytes, t["pdf_caption"])
    except Exception as exc:
        log.exception("Не удалось собрать презентацию")
        await tg.send_message(chat_id, t["error"].format(err=describe_error(exc)[:300]))


async def handle_report(chat_id: int, topic: str) -> None:
    """Режим «доклад»: тема -> связный текст -> .docx + .pdf в чат."""
    t = texts_for(topic)
    try:
        await tg.call("sendChatAction", chat_id=chat_id, action="typing")
        report = await generate_report(topic[:MAX_TOPIC_CHARS])

        await tg.call("sendChatAction", chat_id=chat_id, action="upload_document")
        docx_bytes = await asyncio.to_thread(build_docx, report)
        pdf_bytes = await asyncio.to_thread(build_report_pdf, report)

        base = slugify(report["title"])
        caption = t["caption_report"].format(
            title=report["title"],
            words=report_word_count(report),
            sections=len(report["sections"]),
        )
        await tg.send_document(chat_id, f"{base}-doklad.docx", docx_bytes, caption)
        await tg.send_document(chat_id, f"{base}-doklad.pdf", pdf_bytes, t["pdf_caption"])
    except Exception as exc:
        log.exception("Не удалось собрать доклад")
        await tg.send_message(chat_id, t["error"].format(err=describe_error(exc)[:300]))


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
            "pending_topics": len(PENDING),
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

    callback = update.get("callback_query") or {}
    if callback:
        return _handle_callback(callback, background)

    message = update.get("message") or update.get("edited_message") or {}
    chat_id = (message.get("chat") or {}).get("id")
    text = (message.get("text") or message.get("caption") or "").strip()
    if not chat_id:
        return Response(status_code=200)

    if text.startswith("/"):
        command = text.split()[0].split("@")[0]
        if command in ("/start", "/help"):
            background.add_task(tg.send_message, chat_id, texts_for(text)["start"])
        elif command == "/status":
            background.add_task(tg.send_message, chat_id, "Бот работает. Пришли тему презентации.")
        return Response(status_code=200)

    if not text:
        background.add_task(tg.send_message, chat_id, TEXTS["ru"]["empty"])
        return Response(status_code=200)

    topic = text[:MAX_TOPIC_CHARS]
    t = texts_for(topic)
    session_id = remember(chat_id, topic)
    background.add_task(
        tg.send_message,
        chat_id,
        t["choose"].format(topic=topic[:180]),
        choice_keyboard(topic, session_id),
    )
    return Response(status_code=200)


def _handle_callback(callback: dict, background: BackgroundTasks) -> Response:
    """Кнопка «с картинками» / «без картинок»."""
    data = str(callback.get("data") or "")
    message = callback.get("message") or {}
    chat_id = (message.get("chat") or {}).get("id")
    callback_id = callback.get("id")
    if not chat_id or not data.startswith("deck:"):
        return Response(status_code=200)

    parts = data.split(":")
    mode = parts[1] if len(parts) > 1 else "txt"
    session_id = parts[2] if len(parts) > 2 else ""
    pending = recall(session_id)
    if not pending:
        background.add_task(tg.answer_callback, callback_id, TEXTS["ru"]["expired"])
        background.add_task(
            tg.edit_message, chat_id, message.get("message_id"), TEXTS["ru"]["expired"]
        )
        return Response(status_code=200)

    chat, topic = pending
    with_images = mode == "img"
    t = texts_for(topic)
    background.add_task(tg.answer_callback, callback_id, None)
    if mode == "doc":
        background.add_task(
            tg.edit_message, chat, message.get("message_id"), t["working_report"]
        )
        background.add_task(handle_report, chat, topic)
        return Response(status_code=200)
    background.add_task(
        tg.edit_message,
        chat,
        message.get("message_id"),
        t["working_images" if with_images else "working"].format(n=parse_slide_count(topic)),
    )
    background.add_task(handle_topic, chat, topic, with_images)
    return Response(status_code=200)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("bot:app", host="0.0.0.0", port=int(os.environ.get("PORT", "8000")), log_level="info")
