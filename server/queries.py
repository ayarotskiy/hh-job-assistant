"""SQL для страниц: выборки, которые собирают представления (views.py)."""

from __future__ import annotations

import sqlite3


def applications_with_draft_state(db: sqlite3.Connection) -> list[sqlite3.Row]:
    """Все отклики с вакансией, временем последнего события и состоянием последнего черновика."""
    return db.execute(
        "SELECT a.*, v.hh_id, v.company, v.title, v.salary, v.accredited,"
        " (SELECT max(at) FROM events WHERE application_id = a.id) AS last_at,"
        " (SELECT state FROM drafts WHERE application_id = a.id ORDER BY id DESC LIMIT 1) AS draft_state"
        " FROM applications a JOIN vacancies v ON v.id = a.vacancy_id"
        " ORDER BY coalesce(a.applied_at, '') DESC, a.id DESC"
    ).fetchall()


def recent_events(db: sqlite3.Connection, limit: int = 30) -> list[sqlite3.Row]:
    """Последние события по всем откликам (с компанией и номером отклика)."""
    return db.execute(
        "SELECT ev.*, v.company, a.id AS aid FROM events ev JOIN applications a ON a.id = ev.application_id"
        " JOIN vacancies v ON v.id = a.vacancy_id ORDER BY ev.at DESC, ev.id DESC LIMIT ?",
        (limit,),
    ).fetchall()


def application_card(db: sqlite3.Connection, aid: int) -> sqlite3.Row | None:
    """Отклик вместе с полями вакансии для страницы /a/<id>."""
    return db.execute(
        "SELECT a.*, v.hh_id, v.url, v.company, v.title, v.salary, v.accredited FROM applications a"
        " JOIN vacancies v ON v.id = a.vacancy_id WHERE a.id = ?",
        (aid,),
    ).fetchone()


def application_events(db: sqlite3.Connection, aid: int) -> list[sqlite3.Row]:
    return db.execute("SELECT * FROM events WHERE application_id = ? ORDER BY at DESC, id DESC", (aid,)).fetchall()


def all_facts(db: sqlite3.Connection) -> list[sqlite3.Row]:
    return db.execute("SELECT * FROM facts ORDER BY id").fetchall()


def last_search_ok_at(db: sqlite3.Connection) -> str | None:
    """Время последнего успешного снимка поиска или None."""
    last: str | None = db.execute("SELECT max(at) FROM snapshots WHERE kind = 'search' AND result = 'ok'").fetchone()[0]
    return last


def recent_snapshot_errors(db: sqlite3.Connection, limit: int = 5) -> list[sqlite3.Row]:
    return db.execute(
        "SELECT * FROM snapshots WHERE result IN ('parse_error', 'http_error') ORDER BY id DESC LIMIT ?", (limit,)
    ).fetchall()


def snapshot_has_file(db: sqlite3.Connection, sid: int) -> bool:
    r = db.execute("SELECT file FROM snapshots WHERE id = ?", (sid,)).fetchone()
    return bool(r and r["file"])


def new_vacancies(db: sqlite3.Connection, seen_since: str) -> list[sqlite3.Row]:
    """Оценённые вакансии без отклика, виденные не раньше seen_since; свежие первыми."""
    return db.execute(
        "SELECT v.* FROM vacancies v LEFT JOIN applications a ON a.vacancy_id = v.id"
        " WHERE a.id IS NULL AND v.verdict IS NOT NULL AND v.last_seen_at >= ?"
        " ORDER BY coalesce(v.seen_at, '') DESC, v.id DESC",
        (seen_since,),
    ).fetchall()


def recent_snapshots(db: sqlite3.Connection, limit: int = 50) -> list[sqlite3.Row]:
    return db.execute("SELECT * FROM snapshots ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
