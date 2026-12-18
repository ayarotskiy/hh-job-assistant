"""Каркас страницы и элементов разметки"""

from __future__ import annotations

import html
import os
from collections.abc import Sequence
from datetime import datetime

from store import LABEL, STATUSES, TZ


def esc(s: object) -> str:
    return html.escape(str(s if s is not None else ""))


def fmt_at(iso: str | None) -> str:
    if not iso:
        return ""
    try:
        d = datetime.fromisoformat(iso)
    except ValueError:
        return esc(iso)
    if d.tzinfo is None:
        return d.strftime("%d.%m.%Y")
    return d.astimezone(TZ).strftime("%d.%m %H:%M")


def fmt_day(day: str | None) -> str:
    if day is None:
        return ""
    try:
        return datetime.strptime(day, "%Y-%m-%d").strftime("%d.%m.%Y")
    except ValueError:
        return ""


def accr(v: int | None) -> str:
    marks: dict[int | None, str] = {
        1: '<span class="ok">аккредитация</span>',
        0: '<span class="warn">нет отметки</span>',
    }
    return marks.get(v, '<span class="muted">не проверена</span>')


def badge(status: str) -> str:
    return f'<span class="st st-{esc(status)}">{esc(LABEL.get(status, status))}</span>'


def show_portal_link(groups: Sequence[str]) -> bool:
    """Ссылку «← Портал» не показываем тому, у кого доступ ровно к одному сервису (одна группа, не admin)."""
    gs = [g for g in groups if g]
    return "admin" in gs or len(gs) != 1


def page(title: str, body: str, groups: Sequence[str] = (), nav: str = "", head: str = "") -> str:
    portal = os.environ.get("PORTAL_URL", "")
    logout = os.environ.get("PORTAL_LOGOUT_URL", "")
    left = f'<a href="{esc(portal)}">← Портал</a>' if portal and show_portal_link(groups) else ""
    right = f'<a href="{esc(logout)}">Выйти</a>' if logout else ""
    links = "".join(
        f'<a href="{h}"{" class=cur" if h == nav else ""}>{t}</a>'
        for h, t in (("/", "Подбор"), ("/funnel", "Отклики"), ("/facts", "Факты"), ("/criteria", "Критерии"))
    )
    return f"""<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(title)} · Поиск работы</title><link rel="stylesheet" href="/static/app.css">{head}</head>
<body><header><div class="l">{left}<b>Поиск работы</b></div><nav>{links}</nav><div class="r">{right}</div></header>
<main>{body}</main><script src="/static/app.js" defer></script></body></html>"""


def status_select(current: str) -> str:
    opts = "".join(f'<option value="{k}"{" selected" if k == current else ""}>{v}</option>' for k, v in STATUSES)
    return f'<select name="status">{opts}</select>'
