"""База: подключение, миграции, настройки, общий lock, время, константы домена"""

from __future__ import annotations

import os
import re
import sqlite3
import threading
from collections.abc import Sequence
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from schema import SCHEMA, VACANCY_COLUMNS

# Часовой пояс окна поиска (8–22) и дат отклика; по умолчанию — Новосибирск.
TZ = ZoneInfo(os.environ.get("JOBS_TZ", "Asia/Novosibirsk"))

STATUSES = [
    ("draft", "черновик"),
    ("sent", "отправлен"),
    ("viewed", "просмотрен"),
    ("invited", "приглашение"),
    ("interview", "интервью"),
    ("offer", "оффер"),
    ("rejected", "отказ"),
    ("skipped", "не откликаемся"),
]
LABEL = dict(STATUSES)
CLOSED = {"rejected", "skipped"}

LOCK = threading.Lock()


def utcnow() -> datetime:
    return datetime.now(UTC)


def iso(d: datetime) -> str:
    """Единый формат времени в базе: UTC, секунды."""
    return d.isoformat(timespec="seconds")


def now() -> str:
    return iso(utcnow())


def connect(path: str | None = None) -> sqlite3.Connection:
    db = sqlite3.connect(path or os.environ.get("JOBS_DB", "/var/lib/job-search/jobs.db"), check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    db.executescript(SCHEMA)
    migrate(db)
    return db


def migrate(db: sqlite3.Connection) -> None:
    have = {r["name"] for r in db.execute("PRAGMA table_info(vacancies)")}
    with db:
        for name, decl in VACANCY_COLUMNS:
            if name not in have:
                db.execute(f"ALTER TABLE vacancies ADD COLUMN {name} {decl}")


def get_setting(db: sqlite3.Connection, key: str, default: str = "") -> str:
    r = db.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return r["value"] if r else default


def set_setting(db: sqlite3.Connection, key: str, value: str) -> None:
    db.execute(
        "INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


def add_event(
    db: sqlite3.Connection, app_id: int, kind: str, text: str, at: str | None = None, source: str = "manual"
) -> None:
    db.execute(
        "INSERT INTO events(application_id, at, kind, text, source) VALUES (?,?,?,?,?)",
        (app_id, at or now(), kind, text, source),
    )


def insert_row(db: sqlite3.Connection, sql: str, params: Sequence[object]) -> int:
    """INSERT и id новой строки."""
    rowid = db.execute(sql, params).lastrowid
    assert rowid is not None  # после успешного INSERT в rowid-таблицу id есть всегда
    return rowid


def hh_id_from(s: str | None) -> str | None:
    """Номер вакансии из ссылки hh или из самого номера."""
    m = re.search(r"(\d{6,})", s or "")
    return m.group(1) if m else None
