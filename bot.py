"""Telegram-бот: тема -> презентация (.pptx + .pdf) или доклад (.docx + .pdf).

FastAPI + вебхук Telegram. Бот сам регистрирует вебхук при старте по PUBLIC_URL.
У каждого пользователя свои настройки (слайды, картинки, режим, язык) и своя история.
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
from pathlib import Path
from typing import Any

from fastapi import BackgroundTasks, FastAPI, Request, Response
from fastapi.responses import JSONResponse

import store
import tg
from fetch_fonts import ensure_fonts
from images import attach_images
from layout import ensure_pdf_fonts
from llm import DeckError, generate_deck, generate_report, report_word_count
from render_docx import build_docx
from render_pdf import build_pdf, build_report_pdf
from render_pptx import build_pptx
from texts import TEXTS, parse_slide_count, slugify, texts_for, ui_lang

try:  # локальный запуск: .env.local (секреты Neon) и .env (токены бота)
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parent / ".env.local")
    load_dotenv(Path(__file__).resolve().parent / ".env")
except ImportError:
    pass

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s [%(name)s] %(message)s")
log = logging.getLogger("slides-bot")

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
WEBHOOK_SECRET = os.environ.get("TELEGRAM_WEBHOOK_SECRET", "").strip()
# Render сам задаёт RENDER_EXTERNAL_URL — тогда PUBLIC_URL можно не указывать вручную.
PUBLIC_URL = (
    os.environ.get("PUBLIC_URL") or os.environ.get("RENDER_EXTERNAL_URL") or ""
).strip().rstrip("/")
MAX_TOPIC_CHARS = 1500

# Темы, ожидающие выбора формата: id -> (chat_id, user_id, тема, время).
PENDING: OrderedDict[str, tuple[int, int, str, float]] = OrderedDict()
PENDING_TTL = 3600
MAX_PENDING = 500


def remember(chat_id: int, user_id: int, topic: str) -> str:
    session_id = uuid.uuid4().hex[:12]
    PENDING[session_id] = (chat_id, user_id, topic, time.time())
    while len(PENDING) > MAX_PENDING:
        PENDING.popitem(last=False)
    return session_id


def recall(session_id: str, user_id: int) -> tuple[int, str] | None:
    """Тема из нажатия кнопки — только своя и не старше часа."""
    item = PENDING.get(session_id)
    if not item:
        return None
    chat_id, owner, topic, created = item
    if owner != user_id:
        return None
    PENDING.pop(session_id, None)
    if time.time() - created > PENDING_TTL:
        return None
    return chat_id, topic


def choice_keyboard(topic: str, session_id: str, lang: str = "auto") -> dict:
    t = texts_for(topic, lang)
    return {
        "inline_keyboard": [
            [
                {"text": t["btn_images"], "callback_data": f"deck:img:{session_id}"},
                {"text": t["btn_text"], "callback_data": f"deck:txt:{session_id}"},
            ],
            [{"text": t["btn_report"], "callback_data": f"deck:doc:{session_id}"}],
            [{"text": t["btn_quick"], "callback_data": f"deck:quick:{session_id}"}],
            [
                {"text": t["btn_settings"], "callback_data": "set:open"},
                {"text": t["btn_history"], "callback_data": "hist:open"},
            ],
        ]
    }


def main_keyboard(lang_key: str) -> dict:
    t = TEXTS[lang_key]
    return {
        "keyboard": [[{"text": t["btn_settings"]}, {"text": t["btn_history"]}]],
        "resize_keyboard": True,
    }


def settings_view(user: dict[str, Any], lang_key: str) -> tuple[str, dict]:
    t = TEXTS[lang_key]
    state = t["on"] if user["images"] else t["off"]
    text = t["settings"].format(
        slides=user["slides"],
        images=state,
        mode=t[f"mode_{user['mode']}"],
        lang=t[f"lang_{user['lang']}"],
    )
    keyboard = {
        "inline_keyboard": [
            [
                {"text": "−", "callback_data": "set:s:-"},
                {"text": t["slides_btn"].format(n=user["slides"]), "callback_data": "set:noop"},
                {"text": "+", "callback_data": "set:s:+"},
            ],
            [{"text": t["images_btn"].format(state=state), "callback_data": "set:i"}],
            [{"text": t["mode_btn"].format(mode=t[f"mode_{user['mode']}"]), "callback_data": "set:m"}],
            [{"text": t["lang_btn"].format(lang=t[f"lang_{user['lang']}"]), "callback_data": "set:l"}],
            [
                {"text": t["btn_history"], "callback_data": "hist"},
                {"text": t["btn_close"], "callback_data": "set:close"},
            ],
        ]
    }
    return text, keyboard


def _short(text: str, limit: int = 90) -> str:
    flat = " ".join(str(text or "").split())
    return flat if len(flat) <= limit else flat[: limit - 1].rstrip() + "…"


def history_view(user_id: int, lang_key: str) -> tuple[str, dict]:
    t = TEXTS[lang_key]
    items = store.list_history(user_id, store.SHOWN_HISTORY)
    if not items:
        return t["history_empty"], {
            "inline_keyboard": [[{"text": t["btn_close"], "callback_data": "hist:close"}]]
        }
    lines = [t["history_title"]]
    numbers = []
    for index, item in enumerate(items, start=1):
        when = time.strftime("%d.%m %H:%M", time.localtime(item["created_at"]))
        lines.append(
            t["history_item"].format(
                n=index,
                topic=_short(item["topic"]),
                kind=t[f"kind_{item['kind']}"],
                when=when,
            )
        )
        if index <= 5:
            numbers.append({"text": str(index), "callback_data": f"h:r:{item['id']}"})
    lines += ["", t["history_hint"]]
    keyboard = {"inline_keyboard": []}
    if numbers:
        keyboard["inline_keyboard"].append(numbers)
    keyboard["inline_keyboard"].append(
        [
            {"text": t["history_clear"], "callback_data": "h:clear"},
            {"text": t["btn_close"], "callback_data": "hist:close"},
        ]
    )
    return "\n".join(lines), keyboard


def describe_error(exc: Exception) -> str:
    return str(exc) if isinstance(exc, DeckError) else f"{type(exc).__name__}: {exc}"


async def handle_topic(
    chat_id: int,
    user_id: int,
    topic: str,
    with_images: bool = False,
    slides: int | None = None,
    lang: str = "auto",
) -> None:
    """Полный цикл: тема -> структура -> (картинки) -> .pptx + .pdf -> два файла в чат."""
    t = texts_for(topic, lang)
    slides = slides or parse_slide_count(topic, store.get_user(user_id)["slides"])
    try:
        await tg.call("sendChatAction", chat_id=chat_id, action="typing")
        await tg.send_message(chat_id, t["working_images" if with_images else "working"].format(n=slides))
        deck = await generate_deck(topic[:MAX_TOPIC_CHARS], slides, want_images=with_images, lang=lang)

        images_got = 0
        if with_images:
            await tg.call("sendChatAction", chat_id=chat_id, action="upload_photo")
            images_got = await attach_images(deck, topic)

        await tg.call("sendChatAction", chat_id=chat_id, action="upload_document")
        pptx_bytes = await asyncio.to_thread(build_pptx, deck)
        pdf_bytes = await asyncio.to_thread(build_pdf, deck)

        total = len(deck["slides"]) + 1
        store.add_history(
            user_id,
            chat_id,
            "img" if with_images else "txt",
            topic,
            deck["title"],
            slides=total,
            lang=lang,
        )

        base = slugify(deck["title"])
        if with_images and images_got:
            caption = t["caption_images"].format(title=deck["title"], n=total, images=images_got)
        else:
            caption = t["caption"].format(title=deck["title"], n=total)
            if with_images:
                caption += t["images_failed"]
        await tg.send_document(chat_id, f"{base}.pptx", pptx_bytes, caption)
        await tg.send_document(chat_id, f"{base}.pdf", pdf_bytes, t["pdf_caption"])
    except Exception as exc:
        log.exception("Не удалось собрать презентацию")
        await tg.send_message(chat_id, t["error"].format(err=describe_error(exc)[:300]))


async def handle_report(chat_id: int, user_id: int, topic: str, lang: str = "auto") -> None:
    """Режим «доклад»: тема -> связный текст -> .docx + .pdf в чат."""
    t = texts_for(topic, lang)
    try:
        await tg.call("sendChatAction", chat_id=chat_id, action="typing")
        report = await generate_report(topic[:MAX_TOPIC_CHARS], lang)

        await tg.call("sendChatAction", chat_id=chat_id, action="upload_document")
        docx_bytes = await asyncio.to_thread(build_docx, report)
        pdf_bytes = await asyncio.to_thread(build_report_pdf, report)

        words = report_word_count(report)
        store.add_history(user_id, chat_id, "doc", topic, report["title"], words=words, lang=lang)

        base = slugify(report["title"])
        caption = t["caption_report"].format(
            title=report["title"], words=words, sections=len(report["sections"])
        )
        await tg.send_document(chat_id, f"{base}-doklad.docx", docx_bytes, caption)
        await tg.send_document(chat_id, f"{base}-doklad.pdf", pdf_bytes, t["pdf_caption"])
    except Exception as exc:
        log.exception("Не удалось собрать доклад")
        await tg.send_message(chat_id, t["error"].format(err=describe_error(exc)[:300]))


async def open_settings(chat_id: int, user_id: int, hint: str = "") -> None:
    user = store.get_user(user_id)
    text, keyboard = settings_view(user, ui_lang(user["lang"], hint))
    await tg.send_message(chat_id, text, keyboard)


async def open_history(chat_id: int, user_id: int, hint: str = "") -> None:
    user = store.get_user(user_id)
    text, keyboard = history_view(user_id, ui_lang(user["lang"], hint))
    await tg.send_message(chat_id, text, keyboard)


async def send_start(chat_id: int, user_id: int, hint: str = "") -> None:
    lang_key = ui_lang(store.get_user(user_id)["lang"], hint)
    await tg.send_message(chat_id, TEXTS[lang_key]["start"], main_keyboard(lang_key))


async def apply_setting(
    chat_id: int, user_id: int, message_id: int | None, callback_id: str | None, action: str, hint: str
) -> None:
    """Кнопки экрана настроек: слайды, картинки, режим, язык."""
    user = store.get_user(user_id)
    if action in ("s:+", "s:-"):
        user = store.update_user(
            user_id, chat_id, slides=user["slides"] + (1 if action == "s:+" else -1)
        )
    elif action == "i":
        user = store.update_user(user_id, chat_id, images=0 if user["images"] else 1)
    elif action == "m":
        order = ["img", "txt", "doc"]
        user = store.update_user(user_id, chat_id, mode=order[(order.index(user["mode"]) + 1) % 3])
    elif action == "l":
        order = ["auto", "ru", "en"]
        user = store.update_user(user_id, chat_id, lang=order[(order.index(user["lang"]) + 1) % 3])
    text, keyboard = settings_view(user, ui_lang(user["lang"], hint))
    await tg.answer_callback(callback_id, None)
    await tg.edit_message(chat_id, message_id, text, keyboard)


async def history_action(
    chat_id: int,
    user_id: int,
    message_id: int | None,
    callback_id: str | None,
    data: str,
    hint: str,
) -> None:
    """История: показать, очистить, повторить запись."""
    user = store.get_user(user_id)
    lang = user["lang"]
    lang_key = ui_lang(lang, hint)

    if data == "hist" or data == "h:open":
        text, keyboard = history_view(user_id, lang_key)
        await tg.answer_callback(callback_id, None)
        await tg.edit_message(chat_id, message_id, text, keyboard)
        return

    if data == "hist:close":
        await tg.answer_callback(callback_id, None)
        await tg.delete_message(chat_id, message_id)
        return

    if data == "h:clear":
        store.clear_history(user_id)
        text, keyboard = history_view(user_id, lang_key)
        await tg.answer_callback(callback_id, TEXTS[lang_key]["history_cleared"])
        await tg.edit_message(chat_id, message_id, text, keyboard)
        return

    if data.startswith("h:r:"):
        try:
            item_id = int(data[4:])
        except ValueError:
            await tg.answer_callback(callback_id, None)
            return
        item = store.get_history(user_id, item_id)
        if not item:
            await tg.answer_callback(callback_id, TEXTS[lang_key]["item_missing"])
            return
        t = texts_for(item["topic"], lang)
        await tg.answer_callback(callback_id, None)
        slides = item["slides"] or parse_slide_count(item["topic"], user["slides"])
        if item["kind"] == "doc":
            await tg.edit_message(chat_id, message_id, t["working_report"])
            await handle_report(chat_id, user_id, item["topic"], lang)
        else:
            with_images = item["kind"] == "img"
            await tg.edit_message(
                chat_id,
                message_id,
                t["working_images" if with_images else "working"].format(n=slides),
            )
            await handle_topic(chat_id, user_id, item["topic"], with_images, slides, lang)
        return

    await tg.answer_callback(callback_id, None)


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
    store.init()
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
            "storage": store.backend_name(),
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

    sender = message.get("from") or {}
    user_id = sender.get("id") or chat_id
    hint = sender.get("language_code") or ""
    user = store.get_user(user_id)
    lang_key = ui_lang(user["lang"], hint)
    lowered = text.lower()

    if text in (TEXTS["ru"]["btn_settings"], TEXTS["en"]["btn_settings"]) or lowered in (
        "/settings",
        "/настройки",
    ):
        background.add_task(open_settings, chat_id, user_id, hint)
        return Response(status_code=200)

    if text in (TEXTS["ru"]["btn_history"], TEXTS["en"]["btn_history"]) or lowered in (
        "/history",
        "/история",
    ):
        background.add_task(open_history, chat_id, user_id, hint)
        return Response(status_code=200)

    if text.startswith("/"):
        command = text.split()[0].split("@")[0].lower()
        if command in ("/start", "/help", "/старт", "/помощь"):
            background.add_task(send_start, chat_id, user_id, hint)
        elif command == "/status":
            background.add_task(tg.send_message, chat_id, TEXTS[lang_key]["start"], main_keyboard(lang_key))
        return Response(status_code=200)

    if not text:
        background.add_task(tg.send_message, chat_id, TEXTS[lang_key]["empty"])
        return Response(status_code=200)

    topic = text[:MAX_TOPIC_CHARS]
    session_id = remember(chat_id, user_id, topic)
    background.add_task(
        tg.send_message,
        chat_id,
        texts_for(topic, user["lang"])["choose"].format(topic=topic[:180]),
        choice_keyboard(topic, session_id, user["lang"]),
    )
    return Response(status_code=200)


def _handle_callback(callback: dict, background: BackgroundTasks) -> Response:
    """Кнопки: выбор режима, настройки, история."""
    data = str(callback.get("data") or "")
    message = callback.get("message") or {}
    chat_id = (message.get("chat") or {}).get("id")
    message_id = message.get("message_id")
    callback_id = callback.get("id")
    sender = callback.get("from") or {}
    user_id = sender.get("id") or chat_id
    hint = sender.get("language_code") or ""
    if not chat_id or not user_id:
        return Response(status_code=200)

    if data.startswith("deck:"):
        parts = data.split(":")
        mode = parts[1] if len(parts) > 1 else "txt"
        session_id = parts[2] if len(parts) > 2 else ""
        pending = recall(session_id, user_id)
        if not pending:
            lang_key = ui_lang(store.get_user(user_id)["lang"], hint)
            background.add_task(tg.answer_callback, callback_id, TEXTS[lang_key]["expired"])
            background.add_task(tg.edit_message, chat_id, message_id, TEXTS[lang_key]["expired"])
            return Response(status_code=200)

        chat, topic = pending
        user = store.get_user(user_id)
        kind = user["mode"] if mode == "quick" else mode
        if kind not in ("img", "txt", "doc"):
            kind = "txt"
        t = texts_for(topic, user["lang"])
        background.add_task(tg.answer_callback, callback_id, None)
        if kind == "doc":
            background.add_task(tg.edit_message, chat, message_id, t["working_report"])
            background.add_task(handle_report, chat, user_id, topic, user["lang"])
            return Response(status_code=200)
        with_images = kind == "img"
        slides = parse_slide_count(topic, user["slides"])
        background.add_task(
            tg.edit_message,
            chat,
            message_id,
            t["working_images" if with_images else "working"].format(n=slides),
        )
        background.add_task(handle_topic, chat, user_id, topic, with_images, slides, user["lang"])
        return Response(status_code=200)

    if data.startswith("set:"):
        action = data[4:]
        if action == "open":
            # Из сообщения с выбором режима: открываем настройки отдельным сообщением.
            background.add_task(tg.answer_callback, callback_id, None)
            background.add_task(open_settings, chat_id, user_id, hint)
        elif action == "noop":
            background.add_task(tg.answer_callback, callback_id, None)
        elif action == "close":
            background.add_task(tg.answer_callback, callback_id, None)
            background.add_task(tg.delete_message, chat_id, message_id)
        else:
            background.add_task(
                apply_setting, chat_id, user_id, message_id, callback_id, action, hint
            )
        return Response(status_code=200)

    if data == "hist:open":
        background.add_task(tg.answer_callback, callback_id, None)
        background.add_task(open_history, chat_id, user_id, hint)
    elif data == "hist" or data.startswith(("h:", "hist:")):
        background.add_task(
            history_action, chat_id, user_id, message_id, callback_id, data, hint
        )
    return Response(status_code=200)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("bot:app", host="0.0.0.0", port=int(os.environ.get("PORT", "8000")), log_level="info")
