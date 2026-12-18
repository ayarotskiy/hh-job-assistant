"""Снимки hh и API расширения"""

from __future__ import annotations

import contextlib
import gzip
import json
import os
import sqlite3
import urllib.parse
from datetime import datetime, timedelta
from typing import Any, Literal, TypedDict

import hh
import rules
from rules import VacancyData
from store import LOCK, TZ, get_setting, hh_id_from, insert_row, iso, now, set_setting, utcnow

SNAPSHOT_KEEP_DAYS = 14
SEARCH_EVERY_HOURS = 7
VACANCIES_PER_WINDOW = 25


class Block(TypedDict):
    """Остановка снимков: hh показал капчу или вход. Хранится в settings.hh_block как JSON."""

    reason: str
    at: str
    snapshot_id: int | None


class Task(TypedDict):
    kind: Literal["search", "vacancy"]
    url: str


class NextAnswer(TypedDict):
    task: Task | None
    stop: bool
    reason: str | None


class SnapshotAnswer(TypedDict):
    ok: bool
    result: str
    error: str
    items: int
    id: int
    stop: bool


class BlockAnswer(TypedDict):
    ok: bool
    stop: bool


def snap_dir(db: sqlite3.Connection) -> str | None:
    for r in db.execute("PRAGMA database_list"):
        if r["name"] == "main" and r["file"]:
            return os.path.join(os.path.dirname(r["file"]), "snapshots")
    return None


def utc_ago(delta: timedelta, at: datetime | None = None) -> str:
    return iso((at or utcnow()) - delta)


def in_search_window(at: datetime) -> bool:
    return 8 <= at.astimezone(TZ).hour < 22


def api_next(db: sqlite3.Connection, at: datetime | None = None, manual: bool = False) -> NextAnswer:
    """Одно задание расширению: {task, stop, reason}. Расписание решает сервер.
    manual — «Снять сейчас» в окошке расширения: поиск и ночью (интервал между снимками
    одного URL и лимит вакансий остаются)."""
    at = at or utcnow()
    block = load_block(db)
    if block:
        return {"task": None, "stop": True, "reason": block.get("reason", "block")}
    window = utc_ago(timedelta(hours=SEARCH_EVERY_HOURS), at)
    if manual or in_search_window(at):
        for url in rules.lines(get_setting(db, "search_urls")):
            if not db.execute(
                "SELECT 1 FROM snapshots WHERE kind = 'search' AND url = ? AND at > ?"
                " AND result NOT IN ('captcha', 'login')",
                (url, window),
            ).fetchone():
                return {"task": {"kind": "search", "url": url}, "stop": False, "reason": None}
    done = db.execute(
        "SELECT count(*) FROM snapshots WHERE kind = 'vacancy' AND at > ? AND result NOT IN ('captcha', 'login')",
        (window,),
    ).fetchone()[0]
    if done < VACANCIES_PER_WINDOW:
        v = db.execute(
            "SELECT v.* FROM vacancies v LEFT JOIN applications a ON a.vacancy_id = v.id"
            " WHERE a.id IS NULL AND v.seen_at IS NOT NULL AND v.checked_at IS NULL AND v.hh_id IS NOT NULL"
            " AND coalesce(v.verdict, '') != 'no' AND v.last_seen_at >= ?"
            " ORDER BY v.seen_at, v.id LIMIT 1",
            (utc_ago(timedelta(days=SNAPSHOT_KEEP_DAYS), at),),
        ).fetchone()
        if v:
            return {
                "task": {"kind": "vacancy", "url": v["url"] or f"https://hh.ru/vacancy/{v['hh_id']}"},
                "stop": False,
                "reason": None,
            }
    return {"task": None, "stop": False, "reason": None}


def load_block(db: sqlite3.Connection) -> Block | None:
    """Текущая блокировка hh ({reason, at, snapshot_id}) или None."""
    try:
        return json.loads(get_setting(db, "hh_block") or "null")
    except ValueError:
        return None


def set_block(db: sqlite3.Connection, reason: str, snapshot_id: int | None = None) -> None:
    set_setting(db, "hh_block", json.dumps({"reason": reason, "at": now(), "snapshot_id": snapshot_id}))


def resume(db: sqlite3.Connection) -> None:
    with LOCK, db:
        db.execute("DELETE FROM settings WHERE key = 'hh_block'")


def prune_snapshots(db: sqlite3.Connection) -> None:
    old = db.execute(
        "SELECT id, file FROM snapshots WHERE at < ?", (utc_ago(timedelta(days=SNAPSHOT_KEEP_DAYS)),)
    ).fetchall()
    for r in old:
        if r["file"]:
            with contextlib.suppress(OSError):
                os.remove(r["file"])
        db.execute("DELETE FROM snapshots WHERE id = ?", (r["id"],))


def card_fields(c: hh.Card, accredited_filter: bool = False) -> tuple[VacancyData, int | None]:
    sal = c.get("salary") or {}
    data: VacancyData = {
        "salary_from": sal.get("from"),
        "salary_to": sal.get("to"),
        "currency": sal.get("currency"),
        "gross": sal.get("gross"),
        "experience": c.get("experience", ""),
        "applied": bool(c.get("applied")),
    }
    acc = c.get("accredited")
    if acc is None and accredited_filter:
        acc = 1
    return data, acc


def _insert_vacancy(
    db: sqlite3.Connection, c: hh.Card, data: VacancyData, acc: int | None, url: str, at: str, full: bool
) -> None:
    db.execute(
        "INSERT INTO vacancies(hh_id, company, title, salary, accredited, source, created_at, url, format, city,"
        " text, data, seen_at, last_seen_at, checked_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            c["hh_id"],
            c.get("company", ""),
            c["title"],
            (c.get("salary") or {}).get("text", ""),
            acc,
            "vacancy" if full else "search",
            at,
            url,
            c.get("format", ""),
            c.get("city", ""),
            c.get("text", ""),
            json.dumps(data, ensure_ascii=False),
            at,
            at,
            at if full else None,
        ),
    )


def _update_vacancy(
    db: sqlite3.Connection,
    row: sqlite3.Row,
    c: hh.Card,
    data: VacancyData,
    acc: int | None,
    url: str,
    at: str,
    full: bool,
) -> None:
    """Обновляет вакансию из поиска или со страницы; пустые поля не затирают уже известные."""
    old = json.loads(row["data"] or "{}")
    if not (data["salary_from"] or data["salary_to"]) and (old.get("salary_from") or old.get("salary_to")):
        data["salary_from"] = old.get("salary_from")
        data["salary_to"] = old.get("salary_to")
        data["currency"] = old.get("currency")
        data["gross"] = old.get("gross")
    data["applied"] = data["applied"] or bool(old.get("applied"))
    db.execute(
        "UPDATE vacancies SET last_seen_at = ?, url = ?, company = ?, title = ?, salary = ?, accredited = ?,"
        " format = ?, city = ?, text = ?, data = ?, seen_at = coalesce(seen_at, ?), checked_at = ? WHERE id = ?",
        (
            at,
            url,
            c.get("company") or row["company"],
            c["title"] or row["title"],
            (c.get("salary") or {}).get("text") or row["salary"],
            row["accredited"] if acc is None else acc,
            c.get("format") or row["format"],
            c.get("city") or row["city"],
            c.get("text") or row["text"],
            json.dumps(data, ensure_ascii=False),
            at,
            at if full else row["checked_at"],
            row["id"],
        ),
    )


def upsert_vacancy(
    db: sqlite3.Connection, c: hh.Card, at: str, accredited_filter: bool = False, full: bool = False
) -> None:
    """Карточка или страница вакансии → строка vacancies. Вакансии из импорта не перетираются."""
    data, acc = card_fields(c, accredited_filter)
    row = db.execute("SELECT * FROM vacancies WHERE hh_id = ?", (c["hh_id"],)).fetchone()
    url = c.get("url") or f"https://hh.ru/vacancy/{c['hh_id']}"
    if not row:
        _insert_vacancy(db, c, data, acc, url, at, full)
    elif row["source"] == "import":
        db.execute("UPDATE vacancies SET last_seen_at = ? WHERE id = ?", (at, row["id"]))
    else:
        _update_vacancy(db, row, c, data, acc, url, at, full)


def _save_raw(db: sqlite3.Connection, sid: int, html_text: str) -> str | None:
    """Сырой HTML снимка → gzip в каталоге снимков; путь файла или None, если база не в файле."""
    d = snap_dir(db)
    if not d:
        return None
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, f"{sid}.html.gz")
    with gzip.open(path, "wb") as fh:
        fh.write(html_text.encode("utf-8"))
    return path


def _ingest(db: sqlite3.Connection, kind: str, url: str, html_text: str, at: str) -> int:
    """Разбирает страницу и кладёт вакансии в базу; число разобранных карточек."""
    if kind == "search":
        qs = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        acc_filter = "accredited_it" in qs.get("label", [])
        cards = hh.parse_search(html_text)
        for c in cards:
            upsert_vacancy(db, c, at, accredited_filter=acc_filter)
        return len(cards)
    c = hh.parse_vacancy(html_text, url)
    if not c["hh_id"]:
        raise hh.ParseError("в адресе и на странице нет номера вакансии")
    upsert_vacancy(db, c, at, full=True)
    return 1


def _classify(
    db: sqlite3.Connection,
    kind: str,
    url: str,
    html_text: str,
    status: int | None,
    block: str | None,
    sid: int,
    at: str,
) -> tuple[str, str, int]:
    """Итог снимка: (result, error, items)."""
    if block:
        set_block(db, block, sid)
        return block, "", 0
    if kind == "vacancy" and hh.vacancy_unavailable(html_text):
        return "http_error", f"вакансия закрыта работодателем (HTTP {status})", 0
    if status is not None and status != 200:
        return "http_error", f"HTTP {status}", 0
    try:
        return "ok", "", _ingest(db, kind, url, html_text, at)
    except hh.ParseError as ex:
        return "parse_error", str(ex), 0


def api_snapshot(db: sqlite3.Connection, p: dict[str, Any]) -> SnapshotAnswer | None:
    """Сохраняет снимок, ловит блокировку, разбирает, пересчитывает оценки. Возвращает dict ответа."""
    kind, url, html_text = p.get("kind"), str(p.get("url") or ""), p.get("html")
    if kind not in ("search", "vacancy") or not isinstance(html_text, str):
        return None
    final_url = str(p.get("final_url") or url)
    status = p.get("http_status") if isinstance(p.get("http_status"), int) else None
    at = now()
    with LOCK:
        sid = insert_row(
            db,
            "INSERT INTO snapshots(at, kind, url, final_url, http_status, result) VALUES (?,?,?,?,?, 'ok')",
            (at, kind, url, final_url, status),
        )
        path = _save_raw(db, sid, html_text)
        block = hh.detect_block(final_url, html_text)
        with db:
            result, error, items = _classify(db, kind, url, html_text, status, block, sid, at)
            if kind == "vacancy" and result != "ok":
                hid = hh_id_from(url)
                if hid and not block:
                    db.execute("UPDATE vacancies SET checked_at = ? WHERE hh_id = ?", (at, hid))
            db.execute(
                "UPDATE snapshots SET result = ?, error = ?, items = ?, file = ? WHERE id = ?",
                (result, error, items, path or "", sid),
            )
            prune_snapshots(db)
    rules.rescore_all(db)
    return {"ok": result == "ok", "result": result, "error": error, "items": items, "id": sid, "stop": bool(block)}


def api_block(db: sqlite3.Connection, p: dict[str, Any]) -> BlockAnswer:
    reason = p.get("reason")
    with LOCK, db:
        if reason in ("captcha", "login"):
            sid = insert_row(
                db,
                "INSERT INTO snapshots(at, kind, url, final_url, result, error) VALUES (?,?,?,?,?,?)",
                (
                    now(),
                    "search",
                    str(p.get("url") or ""),
                    str(p.get("final_url") or ""),
                    reason,
                    str(p.get("error") or "")[:500],
                ),
            )
            set_block(db, reason, sid)
            return {"ok": True, "stop": True}
        db.execute(
            "INSERT INTO snapshots(at, kind, url, result, error) VALUES (?,?,?,?,?)",
            (now(), "search", str(p.get("url") or ""), "http_error", str(p.get("error") or "ошибка сети")[:500]),
        )
    return {"ok": True, "stop": False}


def snapshot_html(db: sqlite3.Connection, sid: int) -> bytes | None:
    r = db.execute("SELECT file FROM snapshots WHERE id = ?", (sid,)).fetchone()
    if not r or not r["file"]:
        return None
    try:
        with gzip.open(r["file"], "rb") as fh:
            return fh.read()
    except OSError:
        return None
