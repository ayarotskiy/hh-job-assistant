"""Страницы"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from datetime import timedelta
from typing import Any

import drafts
import queries
from layout import accr, badge, esc, fmt_at, fmt_day, page, status_select
from rules import Reason
from snapshots import SNAPSHOT_KEEP_DAYS, load_block
from store import CLOSED, STATUSES, get_setting, iso, utcnow

DRAFT_MARKS = {
    "queued": ("muted", "письмо в очереди"),
    "running": ("muted", "письмо пишется"),
    "ready": ("ok", "письмо готово"),
    "needs_input": ("warn", "нужны ответы"),
    "failed": ("err", "письмо не вышло"),
}


def draft_mark(state: str | None) -> str:
    if state not in DRAFT_MARKS:
        return ""
    cls, text = DRAFT_MARKS[state]
    return f'<br><span class="{cls}">{text}</span>'


def drafts_banner(db: sqlite3.Connection) -> str:
    c = drafts.counts(db)
    queue = c["queued"] + c["running"]
    if queue and drafts.executor_silent(db):
        seen = get_setting(db, "drafter_seen_at")
        return (
            f'<p class="err">исполнитель на компьютере не отвечает '
            f"(последний раз {fmt_at(seen) or 'не было'}), черновиков в очереди {queue}</p>"
        )
    ready = drafts.ready_waiting(db)
    if queue or ready:
        return f'<p class="muted">черновиков в очереди {queue}, готово {ready}</p>'
    return ""


def apps_table(rows: Sequence[sqlite3.Row]) -> str:
    if not rows:
        return '<p class="muted">пусто</p>'
    out = [
        "<table><tr><th>Компания и вакансия</th><th>Статус</th><th>Отклик</th><th>Аккредитация</th><th>Следующий шаг</th></tr>"
    ]
    for r in rows:
        out.append(
            f'<tr><td><a href="/a/{r["id"]}"><b>{esc(r["company"])}</b></a><br><span class="muted">{esc(r["title"])}</span></td>'
            f"<td>{badge(r['status'])}{draft_mark(r['draft_state']) if r['status'] == 'draft' else ''}</td><td>{fmt_day(r['applied_at'])}</td><td>{accr(r['accredited'])}</td>"
            f"<td>{esc(r['next_step'])}</td></tr>"
        )
    out.append("</table>")
    return "".join(out)


def view_funnel(db: sqlite3.Connection, groups: Sequence[str]) -> str:
    rows = queries.applications_with_draft_state(db)
    counts: dict[str, int] = {}
    for r in rows:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    chips = " ".join(f"{badge(k)} {counts[k]}" for k, _ in STATUSES if counts.get(k))
    active = [r for r in rows if r["status"] not in CLOSED]
    closed = [r for r in rows if r["status"] in CLOSED]
    ev = queries.recent_events(db)
    feed = (
        "".join(
            f'<li><span class="muted">{fmt_at(x["at"])}</span> <a href="/a/{x["aid"]}">{esc(x["company"])}</a> — {esc(x["text"])}</li>'
            for x in ev
        )
        or '<li class="muted">событий нет</li>'
    )
    body = (
        drafts_banner(db) + f'<p class="chips">{chips}</p><p><a class="btn" href="/new">+ отклик или вакансия</a></p>'
        f"<h2>В работе</h2>{apps_table(active)}"
        f'<h2>События</h2><ul class="feed">{feed}</ul>'
        f"<h2>Закрытые</h2>{apps_table(closed)}"
    )
    return page("Отклики", body, groups, nav="/funnel")


def hh_link(r: sqlite3.Row) -> str:
    return r["url"] or (f"https://hh.ru/vacancy/{r['hh_id']}" if r["hh_id"] else "")


REFRESH = '<meta http-equiv="refresh" content="60">'


def _redo_form(aid: int, label: str) -> str:
    return f'<form method="post" action="/a/{aid}/draft"><button>{label}</button></form>'


def _answered_html(db: sqlite3.Connection, aid: int) -> str:
    done = drafts.answered(db, aid)
    if not done:
        return ""
    items = "".join(
        f'<li><b>{esc(q)}</b> — {esc(a)} <form method="post" action="/a/{aid}/fact" class="row">'
        f'<input type="hidden" name="did" value="{did}"><input type="hidden" name="i" value="{i}">'
        f"<button>в факты</button></form></li>"
        for did, i, q, a in done
    )
    return f'<h3>Ответы кандидата</h3><ul class="feed">{items}</ul>'


def _no_draft_html(r: sqlite3.Row, old: str) -> str:
    if r["status"] == "draft":
        return (old or '<p class="muted">нет</p>') + _redo_form(r["id"], "Подготовить письмо")
    return f"<pre>{esc(r['letter'])}</pre>" if r["letter"] else '<p class="muted">нет</p>'


def _questions_form(aid: int, qs: list[list[Any]]) -> str:
    fields = "".join(
        f'<label>{esc(q)}<textarea name="a{i}" rows="2">{esc(a)}</textarea></label>' for i, (q, a) in enumerate(qs)
    )
    return (
        f'<h3>Вопросы модели</h3><form method="post" action="/a/{aid}/answers">{fields}'
        f"<button>Ответить и переделать</button></form>"
    )


def _draft_result_html(r: sqlite3.Row, d: sqlite3.Row, done_html: str) -> str:
    """Письмо модели (ready / needs_input): редактор, оценка шансов, пробелы, вопросы."""
    aid = r["id"]
    gaps = "".join(f"<li>{esc(g)}</li>" for g in drafts.load_list(d["gaps"]))
    qs = [qa for qa in drafts.load_list(d["questions"]) if isinstance(qa, list) and len(qa) == 2]
    link = hh_link(r)
    hh_a = f'<a href="{esc(link)}" rel="noreferrer">открыть на hh</a>' if link else ""
    sent = (
        (
            f'<form method="post" action="/a/{aid}/status"><input type="hidden" name="status" value="sent">'
            f"<button>Отправлено</button></form>"
        )
        if r["status"] == "draft"
        else ""
    )
    out = [
        f'<p class="muted">{"предварительное письмо, нужны ответы" if d["state"] == "needs_input" else "готово"}'
        f" · {fmt_at(d['finished_at'])}</p>"
        f'<form method="post" action="/a/{aid}/letter">'
        f'<textarea id="letter" name="letter" rows="14">{esc(r["letter"] if d["state"] == "ready" else d["letter"])}</textarea>'
        f'<div class="row"><button>Сохранить</button>'
        f'<button type="button" data-copy="letter">Скопировать письмо</button>'
        f"{hh_a}</div></form>",
        f'<div class="row">{sent}{_redo_form(aid, "Переделать")}</div>',
    ]
    if d["fit"]:
        out.append(f"<p><b>Оценка шансов:</b> {esc(d['fit'])}</p>")
    if gaps:
        out.append(f"<p><b>Пробелы:</b></p><ul>{gaps}</ul>")
    if qs:
        out.append(_questions_form(aid, qs))
    out.append(done_html)
    return "".join(out)


def draft_block(db: sqlite3.Connection, r: sqlite3.Row) -> tuple[str, str]:
    """Блок «Черновик» карточки отклика. Возвращает (html, дополнение к head)."""
    aid = r["id"]
    d = drafts.latest(db, aid)
    old = f"<details><summary>прежнее письмо</summary><pre>{esc(r['letter'])}</pre></details>" if r["letter"] else ""
    done_html = _answered_html(db, aid)
    if not d:
        return _no_draft_html(r, old), ""
    if d["state"] in ("queued", "running"):
        what = (
            f"в очереди с {fmt_at(d['requested_at'])}"
            if d["state"] == "queued"
            else f"пишется с {fmt_at(d['started_at'])}"
        )
        return f'<p class="muted">{what}; страница обновляется раз в минуту</p>{old}{done_html}', REFRESH
    if d["state"] == "failed":
        return f'<p class="err">{esc(d["error"])}</p>{_redo_form(aid, "Повторить")}{old}{done_html}', ""
    return _draft_result_html(r, d, done_html), ""


def _app_header(r: sqlite3.Row) -> str:
    link = f"https://hh.ru/vacancy/{esc(r['hh_id'])}" if r["hh_id"] else ""
    return f"""<p><a href="/funnel">← все отклики</a></p>
<h1>{esc(r["company"])}</h1><p>{esc(r["title"])}{f' · <a href="{link}" rel="noreferrer">hh.ru</a>' if link else ""}</p>
<p>{badge(r["status"])} · отклик {fmt_day(r["applied_at"]) or "—"} · {accr(r["accredited"])}{(" · " + esc(r["salary"])) if r["salary"] else ""}</p>"""


def _status_form(r: sqlite3.Row) -> str:
    return f"""<form method="post" action="/a/{r["id"]}/status" class="row">{status_select(r["status"])}
<input name="note" placeholder="комментарий (необязательно)"><button>Сменить статус</button></form>"""


def _edit_form(r: sqlite3.Row) -> str:
    acc_cur = "" if r["accredited"] is None else str(r["accredited"])
    options = "".join(
        f'<option value="{v}"{" selected" if v == acc_cur else ""}>{t}</option>'
        for v, t in (("1", "есть"), ("0", "нет отметки"), ("", "не проверена"))
    )
    return f"""<form method="post" action="/a/{r["id"]}/edit">
<label>Следующий шаг<input name="next_step" value="{esc(r["next_step"])}"></label>
<label>Заметки<textarea name="notes" rows="4">{esc(r["notes"])}</textarea></label>
<label>Аккредитация <select name="accredited">
{options}
</select></label>
<button>Сохранить</button></form>"""


def _events_html(events: Sequence[sqlite3.Row]) -> str:
    feed = "".join(f'<li><span class="muted">{fmt_at(x["at"])}</span> {esc(x["text"])}</li>' for x in events)
    return f"""<h2>События</h2><ul class="feed">{feed or '<li class="muted">нет</li>'}</ul>"""


def _questionnaire_html(r: sqlite3.Row) -> str:
    qa = "".join(f"<dt>{esc(q)}</dt><dd>{esc(a)}</dd>" for q, a in json.loads(r["answers"] or "[]"))
    return f"""<h2>Ответы анкеты</h2>{f"<dl>{qa}</dl>" if qa else '<p class="muted">нет</p>'}"""


def view_app(db: sqlite3.Connection, aid: int, groups: Sequence[str]) -> str | None:
    r = queries.application_card(db, aid)
    if not r:
        return None
    draft_html, head = draft_block(db, r)
    body = "\n".join(
        (
            _app_header(r),
            _status_form(r),
            _edit_form(r),
            _events_html(queries.application_events(db, aid)),
            f"<h2>Черновик</h2>{draft_html}",
            _questionnaire_html(r),
        )
    )
    return page(r["company"], body, groups, head=head)


def view_new(groups: Sequence[str], err: str = "") -> str:
    body = f"""<p><a href="/funnel">← все отклики</a></p><h1>Новый отклик или вакансия</h1>
{f'<p class="err">{esc(err)}</p>' if err else ""}
<form method="post" action="/new">
<label>Ссылка на вакансию hh или её номер<input name="hh" required></label>
<label>Компания<input name="company" required></label>
<label>Вакансия<input name="title" required></label>
<label>Зарплата<input name="salary"></label>
<label>Статус {status_select("draft")}</label>
<label>Дата отклика<input type="date" name="applied_at"></label>
<button>Добавить</button></form>"""
    return page("Новый отклик", body, groups)


def view_facts(db: sqlite3.Connection, groups: Sequence[str]) -> str:
    items = "".join(
        f"""<form method="post" action="/facts/{r["id"]}" class="fact">
<input name="topic" value="{esc(r["topic"])}"><textarea name="text" rows="3">{esc(r["text"])}</textarea>
<div class="row"><button name="op" value="save">Сохранить</button>
<button name="op" value="delete" class="danger">Удалить</button></div></form>"""
        for r in queries.all_facts(db)
    )
    body = f"""<h1>Факты о кандидате</h1>
<p class="muted">Подтверждённое — из этого собираются письма и ответы анкет. Чего здесь нет, черновик не придумывает.</p>
{items}<h2>Добавить</h2><form method="post" action="/facts" class="fact">
<input name="topic" placeholder="тема" required><textarea name="text" rows="3" required></textarea><button>Добавить</button></form>"""
    return page("Факты", body, groups, nav="/facts")


def view_criteria(db: sqlite3.Connection, groups: Sequence[str], err: str = "") -> str:
    def setting(key: str) -> str:
        return get_setting(db, key)

    body = f"""<h1>Критерии поиска</h1>
<p class="muted">По ним сервер оценивает вакансии правилами (без LLM). По одному слову или фразе в строке.</p>
{f'<p class="err">{esc(err)}</p>' if err else ""}
<form method="post" action="/criteria">
<label>Порог зарплаты, ₽ на руки<input name="crit_min_salary" value="{esc(setting("crit_min_salary"))}" inputmode="numeric"></label>
<label>Стоп-слова (жёсткий отсев)<textarea name="crit_stop_words" rows="4">{esc(setting("crit_stop_words"))}</textarea></label>
<label>Плюсы<textarea name="crit_plus_words" rows="4">{esc(setting("crit_plus_words"))}</textarea></label>
<label>Стек<textarea name="crit_stack" rows="4">{esc(setting("crit_stack"))}</textarea></label>
<label>Роли — должность в названии, без неё не «подходит»<textarea name="crit_roles" rows="4">{esc(setting("crit_roles"))}</textarea></label>
<label>Стоп по названию (QA, DevOps, 1С…)<textarea name="crit_title_stop" rows="4">{esc(setting("crit_title_stop"))}</textarea></label>
<label>Города, где подходят офис и гибрид<textarea name="crit_cities" rows="2">{esc(setting("crit_cities"))}</textarea></label>
<label>URL поиска hh (по строке)<textarea name="search_urls" rows="5">{esc(setting("search_urls"))}</textarea></label>
<p class="muted">Только адреса hh.ru. Добавляйте в URL сортировку по дате (<code>order_by=publication_time</code>) и
<code>items_on_page=20</code>: тогда первой страницы хватает, чтобы не пропустить новое.</p>
<label>Заметки (свободный текст)<textarea name="value" rows="6">{esc(setting("criteria"))}</textarea></label>
<button>Сохранить</button></form>"""
    return page("Критерии", body, groups, nav="/criteria")


def _load_reasons(raw: str | None) -> list[Reason]:
    """Причины оценки из JSON в vacancies.reasons; битый JSON — пустой список."""
    try:
        return [(sg, t) for sg, t in json.loads(raw or "[]")]
    except ValueError:
        return []


def reasons_html(raw: str | None, signs: str = "+?-") -> str:
    cls = {"+": "ok", "?": "warn", "-": "err"}
    return "".join(
        f'<li class="{cls.get(sg, "")}">{esc(sg)} {esc(t)}</li>' for sg, t in _load_reasons(raw) if sg in signs
    )


def vacancy_card(v: sqlite3.Row) -> str:
    link = v["url"] or f"https://hh.ru/vacancy/{v['hh_id']}"
    first = next((t for sg, t in _load_reasons(v["reasons"]) if sg in "-?"), "")
    fmt = (
        ", ".join(
            {"remote": "удалённо", "hybrid": "гибрид", "office": "офис"}.get(x, x)
            for x in (v["format"] or "").split(",")
            if x
        )
        or "формат неизвестен"
    )
    return f"""<div class="fact"><b>{esc(v["company"])}</b> · <a href="{esc(link)}" rel="noreferrer">{esc(v["title"])}</a><br>
<span class="muted">{esc(v["salary"]) or "зарплата не указана"} · {esc(fmt)}</span> · {accr(v["accredited"])}
<ul class="feed">{reasons_html(v["reasons"])}</ul>
<div class="row"><form method="post" action="/v/{v["id"]}/take"><button>откликаемся</button></form>
<form method="post" action="/v/{v["id"]}/skip" class="row"><input name="reason" value="{esc(first)}" placeholder="причина">
<button class="danger">не подходит</button></form></div></div>"""


def snap_link(db: sqlite3.Connection, sid: int | None) -> str:
    if not sid:
        return ""
    return f'<a href="/snapshots/{int(sid)}">снимок</a>' if queries.snapshot_has_file(db, sid) else ""


def _hh_status_html(db: sqlite3.Connection) -> str:
    """Верх главной: последний снимок, остановка hh, URL поиска, ошибки снимков."""
    last = queries.last_search_ok_at(db)
    status = [f"<p>Последний снимок поиска: {fmt_at(last) or 'ещё не было'}</p>"]
    block = load_block(db)
    if block:
        what = {"captcha": "реши капчу на hh", "login": "войди в hh"}.get(block.get("reason"), "проверь hh")
        status.append(
            f'<p class="err">hh остановил снимки: {esc(what)}, затем «продолжить» ({fmt_at(block.get("at"))}). '
            f"{snap_link(db, block.get('snapshot_id'))}</p>"
            '<form method="post" action="/hh/resume"><button>продолжить</button></form>'
        )
    if not get_setting(db, "search_urls").strip():
        status.append('<p class="warn">URL поиска не заданы — <a href="/criteria">Критерии</a>.</p>')
    for x in queries.recent_snapshot_errors(db):
        status.append(
            f'<p class="warn">{fmt_at(x["at"])} {esc(x["result"])}: {esc(x["error"])} {snap_link(db, x["id"])}</p>'
        )
    return "".join(status)


def _vacancy_section(title: str, items: list[sqlite3.Row]) -> str:
    return f"<h2>{title} ({len(items)})</h2>" + ("".join(vacancy_card(v) for v in items) or '<p class="muted">нет</p>')


def _rejected_html(items: list[sqlite3.Row]) -> str:
    return "".join(
        f'<li><b>{esc(v["company"])}</b> · {esc(v["title"])}<ul class="feed">{reasons_html(v["reasons"], "-")}</ul></li>'
        for v in items
    )


def view_home(db: sqlite3.Connection, groups: Sequence[str]) -> str:
    status = _hh_status_html(db)
    cutoff = iso(utcnow() - timedelta(days=SNAPSHOT_KEEP_DAYS))
    rows = queries.new_vacancies(db, cutoff)
    by = {k: [r for r in rows if r["verdict"] == k] for k in ("yes", "maybe", "no")}
    body = (
        drafts_banner(db)
        + status
        + _vacancy_section("Подходят", by["yes"])
        + _vacancy_section("Под вопросом", by["maybe"])
        + f"<details><summary>Отсеяно правилами ({len(by['no'])})</summary>"
        f'<ul class="feed">{_rejected_html(by["no"])}</ul></details>'
    )
    return page("Подбор", body, groups, nav="/")


def view_snapshots(db: sqlite3.Connection, groups: Sequence[str]) -> str:
    rows = queries.recent_snapshots(db)
    out = [
        "<h1>Снимки</h1><table><tr><th>#</th><th>Когда</th><th>Вид</th><th>Адрес</th><th>Код</th>"
        "<th>Результат</th><th>Ошибка</th><th>Записей</th></tr>"
    ]
    for r in rows:
        num = f'<a href="/snapshots/{r["id"]}">{r["id"]}</a>' if r["file"] else str(r["id"])
        out.append(
            f"<tr><td>{num}</td><td>{fmt_at(r['at'])}</td><td>{esc(r['kind'])}</td>"
            f"<td>{esc(r['url'][:80])}</td><td>{esc(r['http_status'])}</td><td>{esc(r['result'])}</td>"
            f"<td>{esc(r['error'])}</td><td>{r['items']}</td></tr>"
        )
    out.append("</table>")
    return page(
        "Снимки", "".join(out) if rows else '<h1>Снимки</h1><p class="muted">пока нет</p>', groups, nav="/snapshots"
    )
