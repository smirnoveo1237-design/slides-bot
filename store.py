"""Настройки и история по пользователям: SQLite из стандартной библиотеки.

Каждый запрос к БД фильтруется по user_id — чужую историю и чужие настройки
получить нельзя. Файл БД лежит в DATA_DIR (по умолчанию ./data); если писать
туда некуда, используется системный temp. На free-инстансе Render диск
эфемерный: данные живут, пока контейнер не пересоздан (деплой/рестарт).
"""

from __future__ import annotations

import logging
import os
import sqlite3
import tempfile
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from layout import DEFAULT_SLIDES, MAX_SLIDES, MIN_SLIDES

log = logging.getLogger("slides-bot")

MAX_HISTORY = 50
SHOWN_HISTORY = 10

DEFAULTS: dict[str, Any] = {
    "slides": DEFAULT_SLIDES,
    "images": 1,
    "mode": "img",
    "lang": "auto",
}
MODES = ("img", "txt", "doc")
LANGS = ("auto", "ru", "en")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    user_id    INTEGER PRIMARY KEY,
    chat_id    INTEGER,
    slides     INTEGER NOT NULL DEFAULT 8,
    images     INTEGER NOT NULL DEFAULT 1,
    mode       TEXT    NOT NULL DEFAULT 'img',
    lang       TEXT    NOT NULL DEFAULT 'auto',
    updated_at REAL
);
CREATE TABLE IF NOT EXISTS history (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL,
    chat_id    INTEGER,
    kind       TEXT    NOT NULL,
    topic      TEXT    NOT NULL,
    title      TEXT,
    slides     INTEGER,
    words      INTEGER,
    created_at REAL    NOT NULL
);
CREATE INDEX IF NOT EXISTS history_by_user ON history (user_id, id DESC);
"""

_lock = threading.Lock()
_conn: sqlite3.Connection | None = None


def db_path() -> Path:
    """Путь к файлу БД: DATA_DIR/bot.db, при недоступном каталоге — temp."""
    configured = os.environ.get("DATA_DIR", "").strip()
    base = Path(configured) if configured else Path(__file__).resolve().parent / "data"
    for candidate in (base, Path(tempfile.gettempdir()) / "slides-bot-data"):
        try:
            candidate.mkdir(parents=True, exist_ok=True)
        except OSError:
            continue
        return candidate / "bot.db"
    return Path(tempfile.gettempdir()) / "slides-bot.db"


def _connect() -> sqlite3.Connection:
    global _conn
    if _conn is None:
        path = db_path()
        conn = sqlite3.connect(path, check_same_thread=False, timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL")
        except sqlite3.Error:
            pass
        conn.executescript(SCHEMA)
        conn.commit()
        _conn = conn
        log.info("Хранилище: %s", path)
    return _conn


@contextmanager
def _db() -> Iterator[sqlite3.Connection]:
    with _lock:
        conn = _connect()
        try:
            yield conn
            conn.commit()
        except sqlite3.Error:
            conn.rollback()
            raise


def init() -> bool:
    try:
        with _db():
            pass
        return True
    except Exception as exc:  # noqa: BLE001 - бот должен работать и без истории
        log.error("Хранилище недоступно (%s): настройки и история не сохранятся", exc)
        return False


def get_user(user_id: int) -> dict[str, Any]:
    """Настройки пользователя; для нового — значения по умолчанию."""
    try:
        with _db() as conn:
            row = conn.execute(
                "SELECT slides, images, mode, lang FROM users WHERE user_id = ?", (user_id,)
            ).fetchone()
    except Exception as exc:  # noqa: BLE001
        log.warning("Настройки не прочитались: %s", exc)
        return dict(DEFAULTS)
    data = dict(DEFAULTS)
    if not row:
        return data
    data["slides"] = max(MIN_SLIDES, min(MAX_SLIDES, int(row["slides"] or DEFAULTS["slides"])))
    data["images"] = 1 if row["images"] else 0
    if row["mode"] in MODES:
        data["mode"] = row["mode"]
    if row["lang"] in LANGS:
        data["lang"] = row["lang"]
    return data


def update_user(user_id: int, chat_id: int | None = None, **fields: Any) -> dict[str, Any]:
    """Меняет переданные поля и возвращает актуальные настройки."""
    merged = get_user(user_id)
    if "slides" in fields:
        merged["slides"] = max(MIN_SLIDES, min(MAX_SLIDES, int(fields["slides"])))
    if "images" in fields:
        merged["images"] = 1 if fields["images"] else 0
    if fields.get("mode") in MODES:
        merged["mode"] = fields["mode"]
    if fields.get("lang") in LANGS:
        merged["lang"] = fields["lang"]
    try:
        with _db() as conn:
            conn.execute(
                """
                INSERT INTO users (user_id, chat_id, slides, images, mode, lang, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    chat_id    = COALESCE(excluded.chat_id, users.chat_id),
                    slides     = excluded.slides,
                    images     = excluded.images,
                    mode       = excluded.mode,
                    lang       = excluded.lang,
                    updated_at = excluded.updated_at
                """,
                (
                    user_id,
                    chat_id,
                    merged["slides"],
                    merged["images"],
                    merged["mode"],
                    merged["lang"],
                    time.time(),
                ),
            )
    except Exception as exc:  # noqa: BLE001
        log.warning("Настройки не сохранились: %s", exc)
    return merged


def add_history(
    user_id: int,
    chat_id: int | None,
    kind: str,
    topic: str,
    title: str | None = None,
    slides: int | None = None,
    words: int | None = None,
    lang: str = "auto",
) -> int:
    """Записывает удачный запрос; старые сверх MAX_HISTORY удаляются."""
    try:
        with _db() as conn:
            cursor = conn.execute(
                """
                INSERT INTO history (user_id, chat_id, kind, topic, title, slides, words, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (user_id, chat_id, kind, topic[:500], (title or "")[:200], slides, words, time.time()),
            )
            conn.execute(
                """
                DELETE FROM history WHERE user_id = ? AND id NOT IN (
                    SELECT id FROM history WHERE user_id = ? ORDER BY id DESC LIMIT ?
                )
                """,
                (user_id, user_id, MAX_HISTORY),
            )
            return int(cursor.lastrowid or 0)
    except Exception as exc:  # noqa: BLE001
        log.warning("История не записалась (%s): %s", kind, exc)
        return 0


def list_history(user_id: int, limit: int = SHOWN_HISTORY) -> list[dict[str, Any]]:
    """Последние запросы этого пользователя, новые сверху."""
    try:
        with _db() as conn:
            rows = conn.execute(
                """
                SELECT id, kind, topic, title, slides, words, created_at
                FROM history WHERE user_id = ? ORDER BY id DESC LIMIT ?
                """,
                (user_id, max(1, min(MAX_HISTORY, limit))),
            ).fetchall()
    except Exception as exc:  # noqa: BLE001
        log.warning("История не прочиталась: %s", exc)
        return []
    return [dict(row) for row in rows]


def get_history(user_id: int, item_id: int) -> dict[str, Any] | None:
    """Одна запись — только своя: user_id обязателен в условии."""
    try:
        with _db() as conn:
            row = conn.execute(
                """
                SELECT id, kind, topic, title, slides, words, created_at
                FROM history WHERE id = ? AND user_id = ?
                """,
                (item_id, user_id),
            ).fetchone()
    except Exception as exc:  # noqa: BLE001
        log.warning("Запись истории не прочиталась: %s", exc)
        return None
    return dict(row) if row else None


def clear_history(user_id: int) -> int:
    try:
        with _db() as conn:
            cursor = conn.execute("DELETE FROM history WHERE user_id = ?", (user_id,))
            return int(cursor.rowcount or 0)
    except Exception as exc:  # noqa: BLE001
        log.warning("История не очистилась: %s", exc)
        return 0
