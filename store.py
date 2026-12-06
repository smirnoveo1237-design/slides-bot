"""Настройки и история по пользователям.

Основное хранилище — PostgreSQL из переменной DATABASE_URL: оно живёт отдельно от
контейнера Render, поэтому деплой и перезапуск данные не обнуляют. Без DATABASE_URL
(локальный запуск) используется SQLite в DATA_DIR.

Каждый запрос фильтруется по user_id — чужую историю и чужие настройки получить нельзя.
Если база недоступна, бот продолжает работать со значениями по умолчанию и пишет в лог.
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

SCHEMA_SQLITE = """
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

SCHEMA_POSTGRES = """
CREATE TABLE IF NOT EXISTS users (
    user_id    BIGINT PRIMARY KEY,
    chat_id    BIGINT,
    slides     INTEGER NOT NULL DEFAULT 8,
    images     INTEGER NOT NULL DEFAULT 1,
    mode       TEXT    NOT NULL DEFAULT 'img',
    lang       TEXT    NOT NULL DEFAULT 'auto',
    updated_at DOUBLE PRECISION
);
CREATE TABLE IF NOT EXISTS history (
    id         BIGSERIAL PRIMARY KEY,
    user_id    BIGINT NOT NULL,
    chat_id    BIGINT,
    kind       TEXT    NOT NULL,
    topic      TEXT    NOT NULL,
    title      TEXT,
    slides     INTEGER,
    words      INTEGER,
    created_at DOUBLE PRECISION NOT NULL
);
CREATE INDEX IF NOT EXISTS history_by_user ON history (user_id, id DESC);
"""

_lock = threading.Lock()
_backend: _Backend | None = None


class _Backend:
    """Одна общая обёртка: SQL пишется с `?`, для Postgres подменяется на `%s`."""

    def __init__(self, conn: Any, dialect: str, label: str, dsn: str = "") -> None:
        self.conn = conn
        self.dialect = dialect
        self.label = label
        self.dsn = dsn

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> Any:
        if self.dialect == "postgres":
            sql = sql.replace("?", "%s")
        try:
            return self.conn.execute(sql, params)
        except Exception:
            # Neon гасит compute при простое, и открытое соединение умирает:
            # один раз переподключаемся и повторяем запрос.
            if self.dialect != "postgres" or not self.dsn:
                raise
            self._reconnect()
            return self.conn.execute(sql, params)

    def _reconnect(self) -> None:
        import psycopg
        from psycopg.rows import dict_row

        try:
            self.conn.close()
        except Exception as exc:  # noqa: BLE001 - старое соединение уже мертво
            log.debug("Старое соединение не закрылось: %s", exc)
        self.conn = psycopg.connect(
            self.dsn, autocommit=True, connect_timeout=15, row_factory=dict_row
        )
        log.info("Переподключение к PostgreSQL")

    def run_script(self, script: str) -> None:
        for statement in script.split(";"):
            if statement.strip():
                self.execute(statement)


def _sqlite_path() -> Path:
    """Путь к файлу SQLite: DATA_DIR/bot.db, при недоступном каталоге — temp."""
    configured = os.environ.get("DATA_DIR", "").strip()
    base = Path(configured) if configured else Path(__file__).resolve().parent / "data"
    for candidate in (base, Path(tempfile.gettempdir()) / "slides-bot-data"):
        try:
            candidate.mkdir(parents=True, exist_ok=True)
        except OSError:
            continue
        return candidate / "bot.db"
    return Path(tempfile.gettempdir()) / "slides-bot.db"


def _postgres_dsn() -> str:
    dsn = (os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_URL") or "").strip()
    if dsn.startswith("postgres://"):
        dsn = "postgresql://" + dsn[len("postgres://") :]
    return dsn


def _connect_postgres(dsn: str) -> _Backend:
    import psycopg  # только для Postgres; локально пакет может быть не нужен
    from psycopg.rows import dict_row

    conn = psycopg.connect(dsn, autocommit=True, connect_timeout=15, row_factory=dict_row)
    backend = _Backend(conn, "postgres", "postgres", dsn)
    backend.run_script(SCHEMA_POSTGRES)
    return backend


def _connect_sqlite() -> _Backend:
    path = _sqlite_path()
    conn = sqlite3.connect(path, check_same_thread=False, timeout=10, isolation_level=None)
    conn.row_factory = sqlite3.Row
    backend = _Backend(conn, "sqlite", f"sqlite:{path}")
    try:
        conn.execute("PRAGMA journal_mode=WAL")
    except sqlite3.Error:
        pass
    backend.run_script(SCHEMA_SQLITE)
    return backend


def _connect() -> _Backend:
    global _backend
    if _backend is not None:
        return _backend
    dsn = _postgres_dsn()
    if dsn:
        try:
            _backend = _connect_postgres(dsn)
            log.info("Хранилище: PostgreSQL (DATABASE_URL)")
            return _backend
        except Exception as exc:  # noqa: BLE001 - без базы бот всё равно должен отвечать
            log.error("PostgreSQL недоступен (%s) — временно работаю на SQLite", exc)
    _backend = _connect_sqlite()
    log.info("Хранилище: %s", _backend.label)
    return _backend


@contextmanager
def _db() -> Iterator[_Backend]:
    with _lock:
        backend = _connect()
        try:
            yield backend
        except sqlite3.Error:
            backend.conn.rollback()
            raise


def backend_name() -> str:
    """Куда пишутся данные: «postgres» или «sqlite» (для /status и логов)."""
    try:
        return _connect().dialect
    except Exception:  # noqa: BLE001
        return "unavailable"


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
        with _db() as db:
            row = db.execute(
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
        with _db() as db:
            db.execute(
                """
                INSERT INTO users (user_id, chat_id, slides, images, mode, lang, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (user_id) DO UPDATE SET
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
        with _db() as db:
            insert = """
                INSERT INTO history (user_id, chat_id, kind, topic, title, slides, words, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """
            values = (
                user_id,
                chat_id,
                kind,
                topic[:500],
                (title or "")[:200],
                slides,
                words,
                time.time(),
            )
            if db.dialect == "postgres":
                row = db.execute(insert + " RETURNING id", values).fetchone()
                item_id = int(row["id"]) if row else 0
            else:
                item_id = int(db.execute(insert, values).lastrowid or 0)
            db.execute(
                """
                DELETE FROM history WHERE user_id = ? AND id NOT IN (
                    SELECT id FROM history WHERE user_id = ? ORDER BY id DESC LIMIT ?
                )
                """,
                (user_id, user_id, MAX_HISTORY),
            )
            return item_id
    except Exception as exc:  # noqa: BLE001
        log.warning("История не записалась (%s): %s", kind, exc)
        return 0


def list_history(user_id: int, limit: int = SHOWN_HISTORY) -> list[dict[str, Any]]:
    """Последние запросы этого пользователя, новые сверху."""
    try:
        with _db() as db:
            rows = db.execute(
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
        with _db() as db:
            row = db.execute(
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
        with _db() as db:
            cursor = db.execute("DELETE FROM history WHERE user_id = ?", (user_id,))
            return int(cursor.rowcount or 0)
    except Exception as exc:  # noqa: BLE001
        log.warning("История не очистилась: %s", exc)
        return 0
