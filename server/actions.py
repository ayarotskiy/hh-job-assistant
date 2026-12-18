"""Действия из форм"""

from __future__ import annotations

import re
import sqlite3
import urllib.parse
from datetime import datetime

import drafts
import rules
from store import LABEL, LOCK, TZ, add_event, hh_id_from, insert_row, now, set_setting

type Form = dict[str, str]


def do_status(db: sqlite3.Connection, aid: int, f: Form) -> bool:
    st = f.get("status", "")
    if st not in LABEL:
        return False
    with LOCK, db:
        r = db.execute("SELECT status, applied_at FROM applications WHERE id = ?", (aid,)).fetchone()
        if not r:
            return False
        note = f.get("note", "").strip()
        if st != r["status"]:
            applied = r["applied_at"]
            if st == "sent" and not applied:
                applied = datetime.now(TZ).strftime("%Y-%m-%d")
            db.execute(
                "UPDATE applications SET status = ?, applied_at = ?, updated_at = ? WHERE id = ?",
                (st, applied, now(), aid),
            )
            add_event(db, aid, "status", LABEL[st] + (f": {note}" if note else ""))
        elif note:
            add_event(db, aid, "note", note)
    return True


def do_edit(db: sqlite3.Connection, aid: int, f: Form) -> bool:
    acc_raw = f.get("accredited", "")
    acc = int(acc_raw) if acc_raw in ("0", "1") else None
    with LOCK, db:
        r = db.execute("SELECT a.next_step, a.vacancy_id FROM applications a WHERE a.id = ?", (aid,)).fetchone()
        if not r:
            return False
        ns = f.get("next_step", "").strip()
        db.execute(
            "UPDATE applications SET next_step = ?, notes = ?, updated_at = ? WHERE id = ?",
            (ns, f.get("notes", "").strip(), now(), aid),
        )
        db.execute("UPDATE vacancies SET accredited = ? WHERE id = ?", (acc, r["vacancy_id"]))
        if ns and ns != r["next_step"]:
            add_event(db, aid, "note", f"следующий шаг: {ns}")
    return True


def do_draft(db: sqlite3.Connection, aid: int) -> bool:
    with LOCK, db:
        drafts.enqueue(db, aid)
        return db.execute("SELECT 1 FROM applications WHERE id = ?", (aid,)).fetchone() is not None


def do_letter(db: sqlite3.Connection, aid: int, f: Form) -> bool:
    with LOCK, db:
        if not db.execute("SELECT 1 FROM applications WHERE id = ?", (aid,)).fetchone():
            return False
        db.execute(
            "UPDATE applications SET letter = ?, updated_at = ? WHERE id = ?", (f.get("letter", "").strip(), now(), aid)
        )
    return True


def do_answers(db: sqlite3.Connection, aid: int, f: Form) -> bool:
    answers: list[str] = []
    i = 0
    while f"a{i}" in f:
        answers.append(f[f"a{i}"])
        i += 1
    return drafts.save_answers(db, aid, answers) is not None


def do_answer_fact(db: sqlite3.Connection, aid: int, f: Form) -> bool:
    try:
        did, i = int(f.get("did", "")), int(f.get("i", ""))
    except ValueError:
        return False
    d = db.execute("SELECT application_id FROM drafts WHERE id = ?", (did,)).fetchone()
    return bool(d) and d["application_id"] == aid and drafts.answer_to_fact(db, did, i)


def do_new(db: sqlite3.Connection, f: Form) -> tuple[int | None, str]:
    hh = hh_id_from(f.get("hh", ""))
    company, title = f.get("company", "").strip(), f.get("title", "").strip()
    st = f.get("status", "draft")
    if not hh or not company or not title or st not in LABEL:
        return None, "нужны номер или ссылка hh, компания и вакансия"
    with LOCK, db:
        if db.execute("SELECT 1 FROM vacancies WHERE hh_id = ?", (hh,)).fetchone():
            return None, f"вакансия {hh} уже есть"
        vid = insert_row(
            db,
            "INSERT INTO vacancies(hh_id, company, title, salary, source, created_at) VALUES (?,?,?,?,?,?)",
            (hh, company, title, f.get("salary", "").strip(), "manual", now()),
        )
        day = f.get("applied_at") or (datetime.now(TZ).strftime("%Y-%m-%d") if st == "sent" else None)
        aid = insert_row(
            db,
            "INSERT INTO applications(vacancy_id, status, applied_at, updated_at) VALUES (?,?,?,?)",
            (vid, st, day, now()),
        )
        add_event(db, aid, "status", "добавлено: " + LABEL[st])
    return aid, ""


def do_fact(db: sqlite3.Connection, fid: int | None, f: Form) -> None:
    with LOCK, db:
        if fid is None:
            if f.get("topic", "").strip() and f.get("text", "").strip():
                db.execute(
                    "INSERT INTO facts(topic, text, updated_at) VALUES (?,?,?)",
                    (f["topic"].strip(), f["text"].strip(), now()),
                )
        elif f.get("op") == "delete":
            db.execute("DELETE FROM facts WHERE id = ?", (fid,))
        else:
            db.execute(
                "UPDATE facts SET topic = ?, text = ?, updated_at = ? WHERE id = ?",
                (f.get("topic", "").strip(), f.get("text", "").strip(), now(), fid),
            )


def do_criteria(db: sqlite3.Connection, f: Form) -> str:
    """Сохраняет только присланные поля. Возвращает текст ошибки или ''."""
    if "search_urls" in f:
        urls = rules.lines(f["search_urls"])
        for u in urls:
            host = urllib.parse.urlsplit(u).hostname or ""
            if not u.startswith("https://") or not (host == "hh.ru" or host.endswith(".hh.ru")):
                return f"адрес не с hh.ru: {u}"
    with LOCK, db:
        if "value" in f:
            set_setting(db, "criteria", f["value"].strip())
        if "crit_min_salary" in f:
            set_setting(db, "crit_min_salary", re.sub(r"\D", "", f["crit_min_salary"]))
        for k in (
            "crit_stop_words",
            "crit_plus_words",
            "crit_stack",
            "crit_roles",
            "crit_title_stop",
            "crit_cities",
            "search_urls",
        ):
            if k in f:
                set_setting(db, k, "\n".join(rules.lines(f[k])))
    rules.rescore_all(db)
    return ""


def do_take(db: sqlite3.Connection, vid: int) -> int | None:
    with LOCK, db:
        v = db.execute("SELECT id FROM vacancies WHERE id = ?", (vid,)).fetchone()
        if not v:
            return None
        old = db.execute("SELECT id FROM applications WHERE vacancy_id = ?", (vid,)).fetchone()
        if old:
            if not db.execute("SELECT 1 FROM drafts WHERE application_id = ?", (old["id"],)).fetchone():
                drafts.enqueue(db, old["id"])
            return old["id"]
        aid = insert_row(
            db, "INSERT INTO applications(vacancy_id, status, updated_at) VALUES (?, 'draft', ?)", (vid, now())
        )
        add_event(db, aid, "status", "добавлено из подбора")
        drafts.enqueue(db, aid)
    return aid


def do_skip(db: sqlite3.Connection, vid: int, reason: str) -> int | None:
    with LOCK, db:
        if not db.execute("SELECT 1 FROM vacancies WHERE id = ?", (vid,)).fetchone():
            return None
        old = db.execute("SELECT id FROM applications WHERE vacancy_id = ?", (vid,)).fetchone()
        if old:
            return old["id"]
        aid = insert_row(
            db, "INSERT INTO applications(vacancy_id, status, updated_at) VALUES (?, 'skipped', ?)", (vid, now())
        )
        reason = reason.strip()
        add_event(db, aid, "status", "не откликаемся" + (f": {reason}" if reason else ""))
    return aid
