"""Импорт начальных данных (CLI jobs.py import)"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from store import LABEL, LOCK, add_event, insert_row, now, set_setting

# (ключ настройки, ключ в criteria_rules)
CRITERIA_RULES = (
    ("crit_min_salary", "min_salary"),
    ("crit_stop_words", "stop_words"),
    ("crit_plus_words", "plus_words"),
    ("crit_stack", "stack"),
    ("crit_roles", "roles"),
    ("crit_title_stop", "title_stop"),
    ("crit_cities", "cities"),
)


def _import_application(db: sqlite3.Connection, a: dict[str, Any]) -> bool:
    """Отклик из seed; True, если добавлен (вакансия с таким hh_id уже есть — пропуск)."""
    if db.execute("SELECT id FROM vacancies WHERE hh_id = ?", (a["hh_id"],)).fetchone():
        return False
    vid = insert_row(
        db,
        "INSERT INTO vacancies(hh_id, company, title, salary, accredited, source, created_at) VALUES (?,?,?,?,?,?,?)",
        (a["hh_id"], a["company"], a["title"], a.get("salary", ""), a.get("accredited"), "import", now()),
    )
    aid = insert_row(
        db,
        "INSERT INTO applications(vacancy_id, status, applied_at, letter, answers, notes, updated_at)"
        " VALUES (?,?,?,?,?,?,?)",
        (
            vid,
            a["status"],
            a.get("applied_at"),
            a.get("letter", ""),
            json.dumps(a.get("answers", []), ensure_ascii=False),
            a.get("notes", ""),
            now(),
        ),
    )
    day = a.get("applied_at")
    st_day = a.get("status_at")  # когда пришёл отказ, решили не откликаться и т. п.
    st_at = st_day or None  # только дата: время неизвестно
    if a["status"] == "skipped":
        add_event(db, aid, "status", "не откликаемся", at=st_at, source="import")
    else:
        at = day or None
        add_event(db, aid, "status", "отклик отправлен", at=at, source="import")
        if a["status"] != "sent":
            add_event(db, aid, "status", LABEL[a["status"]], at=st_at, source="import")
    return True


def _import_facts(db: sqlite3.Connection, seed: dict[str, Any]) -> None:
    if not db.execute("SELECT 1 FROM facts LIMIT 1").fetchone():
        for topic, text in seed.get("facts", []):
            db.execute("INSERT INTO facts(topic, text, updated_at) VALUES (?,?,?)", (topic, text, now()))


def _import_settings(db: sqlite3.Connection, seed: dict[str, Any]) -> None:
    if seed.get("criteria") and not db.execute("SELECT 1 FROM settings WHERE key = 'criteria'").fetchone():
        db.execute("INSERT INTO settings(key, value) VALUES ('criteria', ?)", (seed["criteria"],))
    cr = seed.get("criteria_rules") or {}
    for key, name in CRITERIA_RULES:
        v = cr.get(name)
        if v and not db.execute("SELECT 1 FROM settings WHERE key = ?", (key,)).fetchone():
            set_setting(db, key, "\n".join(v) if isinstance(v, list) else str(v))
    urls = seed.get("search_urls")
    if urls and not db.execute("SELECT 1 FROM settings WHERE key = 'search_urls'").fetchone():
        set_setting(db, "search_urls", "\n".join(urls))


def import_seed(db: sqlite3.Connection, seed: dict[str, Any]) -> int:
    added = 0
    with LOCK, db:
        for a in seed.get("applications", []):
            if _import_application(db, a):
                added += 1
        _import_facts(db, seed)
        _import_settings(db, seed)
    return added
