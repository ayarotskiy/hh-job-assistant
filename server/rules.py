"""Оценка вакансии правилами по критериям: подходит / под вопросом / нет, причины словами.

Без LLM. Личных значений по умолчанию нет: порог, стоп-слова и плюсы приходят из settings.
vac — dict: title, text, format ('remote,hybrid,office' или ''), accredited (1/0/None),
data (dict: salary_from, salary_to, currency, gross, applied).
crit — dict: min_salary (int|None), stop_words, plus_words, stack, roles, title_stop, cities (списки строк).
cities — города, где подходят офис и гибрид: без удалёнки вакансия в таком городе не отсеивается.
roles — слова должности: «подходит» только если одно из них есть в названии (иначе «AI» в тексте
делает подходящими Go, QA и фронтенд). title_stop — отсев только по названию (QA, DevOps, 1С…):
в тексте эти слова встречаются и в подходящих вакансиях («интеграция с 1С»).
"""

from __future__ import annotations

import json
import re
import sqlite3
from re import Match
from typing import Literal, TypedDict

NET_RATIO = 0.87

type Sign = Literal["+", "?", "-"]
type Reason = tuple[Sign, str]
type Verdict = Literal["yes", "maybe", "no"]


class Criteria(TypedDict, total=False):
    min_salary: int | None
    stop_words: list[str]
    plus_words: list[str]
    stack: list[str]
    roles: list[str]
    title_stop: list[str]
    cities: list[str]


class VacancyData(TypedDict, total=False):
    """Разобранные поля вакансии, лежат в vacancies.data как JSON."""

    salary_from: int | None
    salary_to: int | None
    currency: str | None
    gross: bool | None
    experience: str
    applied: bool


class Vacancy(TypedDict, total=False):
    title: str
    text: str
    format: str
    city: str
    accredited: int | None
    data: VacancyData


def lines(value: str | None) -> list[str]:
    return [x.strip() for x in (value or "").splitlines() if x.strip()]


def load_criteria(db: sqlite3.Connection) -> Criteria:
    s = {r["key"]: r["value"] for r in db.execute("SELECT key, value FROM settings WHERE key LIKE 'crit_%'")}
    try:
        min_salary = int(re.sub(r"\D", "", s.get("crit_min_salary", "")) or 0) or None
    except ValueError:
        min_salary = None
    return {
        "min_salary": min_salary,
        "stop_words": lines(s.get("crit_stop_words")),
        "plus_words": lines(s.get("crit_plus_words")),
        "stack": lines(s.get("crit_stack")),
        "roles": lines(s.get("crit_roles")),
        "title_stop": lines(s.get("crit_title_stop")),
        "cities": lines(s.get("crit_cities")),
    }


def _find(word: str, text: str) -> Match[str] | None:
    """Слово целиком; «агентн*» — по началу слова (агентной, агентная…)."""
    if word.endswith("*"):
        return re.search(r"(?<!\w)" + re.escape(word[:-1]), text, re.I)
    return re.search(r"(?<!\w)" + re.escape(word) + r"(?!\w)", text, re.I)


def _quote(text: str, m: Match[str]) -> str:
    a, b = max(0, m.start() - 40), min(len(text), m.end() + 40)
    return ("…" if a else "") + " ".join(text[a:b].split()) + ("…" if b < len(text) else "")


def _money(n: float) -> str:
    return f"{round(n):,}".replace(",", " ")


def _format_reasons(fmt: list[str], city: str, crit: Criteria) -> list[Reason]:
    remote = "remote" in fmt
    local = bool(city) and any(city.lower() == c.lower() for c in crit.get("cities", []))
    if not fmt:
        return [("?", "формат работы неизвестен")]
    if not remote and local:
        return [("?", f"без удалёнки, но в городе из списка ({city}): " + ", ".join(fmt))]
    if not remote:
        return [("-", "удалёнки нет, формат: " + ", ".join(fmt))]
    return []


def _accreditation_reasons(acc: int | None) -> list[Reason]:
    if acc == 0:
        return [("-", "нет отметки аккредитации")]
    if acc is None:
        return [("?", "аккредитация неизвестна")]
    return []


def _salary_reasons(data: VacancyData, crit: Criteria) -> list[Reason]:
    lo, hi, cur, gross = data.get("salary_from"), data.get("salary_to"), data.get("currency"), data.get("gross")
    if not lo and not hi:
        return [("?", "зарплата не указана")]
    if cur != "RUR":
        return [("?", f"зарплата не в рублях ({cur or 'валюта не указана'})")]
    min_salary = crit.get("min_salary")
    if not min_salary or not hi:
        return []
    top = hi * NET_RATIO if gross else hi
    if top >= min_salary:
        return []
    how = f"до {_money(hi)} до вычета ≈ {_money(top)} на руки" if gross else f"до {_money(hi)} на руки"
    return [("-", f"вилка {how}, порог {_money(min_salary)}")]


def _stop_word_reasons(title: str, text: str, crit: Criteria) -> list[Reason]:
    reasons: list[Reason] = []
    for w in crit.get("stop_words", []):
        m = _find(w, title)
        where, src = "названии", title
        if not m:
            m = _find(w, text)
            where, src = "тексте", text
        if m:
            reasons.append(("-", f"стоп-слово «{w}» в {where}: «{_quote(src, m)}»"))
    return reasons


def _title_stop_reasons(title: str, crit: Criteria) -> list[Reason]:
    for w in crit.get("title_stop", []):
        if _find(w, title):
            return [("-", f"«{w.rstrip('*')}» в названии: «{title}»")]
    return []


def _role_in_title(title: str, crit: Criteria) -> str | None:
    if not crit.get("roles"):
        return None
    return next((w for w in crit["roles"] if _find(w, title)), None)


def _role_reasons(role: str | None, crit: Criteria) -> list[Reason]:
    if crit.get("roles") and not role:
        return [("?", "в названии нет должности из списка ролей")]
    return []


def _page_reasons(text: str, data: VacancyData) -> list[Reason]:
    reasons: list[Reason] = []
    if not text:
        reasons.append(("?", "оценена только по карточке, страница вакансии ещё не разобрана"))
    if data.get("applied"):
        reasons.append(("?", "hh: вы уже откликались"))
    return reasons


def _plus_and_stack(title: str, text: str, crit: Criteria) -> tuple[int, int, list[Reason]]:
    """«Подходит» — только за плюс (ИИ в разработке и т. п.); совпадение по стеку само по себе
    даёт «под вопросом»: C#-вакансия не становится подходящей оттого, что C# знаком."""
    plus = stack = 0
    matched: list[Reason] = []
    seen: set[str] = set()
    for kind, words in (("plus", crit.get("plus_words", [])), ("stack", crit.get("stack", []))):
        for w in words:
            if w.lower() in seen:
                continue
            seen.add(w.lower())
            if _find(w, title) or _find(w, text):
                if kind == "plus":
                    plus += 1
                else:
                    stack += 1
                label = f"«{w.rstrip('*')}»" + ("" if kind == "plus" else " (стек)")
                matched.append(("+", f"{label} в {'названии' if _find(w, title) else 'тексте'}"))
    return plus, stack, matched


def _coverage_reasons(text: str, plus: int, stack: int, crit: Criteria) -> list[Reason]:
    if text and not plus and not stack and (crit.get("plus_words") or crit.get("stack")):
        return [("-", "в тексте вакансии нет ни плюсов, ни слов из стека")]
    if text and not plus and crit.get("plus_words"):
        return [("?", "ИИ в разработке не упомянут (нет слов-плюсов)")]
    return []


def _verdict(
    reasons: list[Reason], acc: int | None, remote: bool, plus: int, role: str | None, crit: Criteria
) -> Verdict:
    if any(r[0] == "-" for r in reasons):
        return "no"
    if acc == 1 and remote and plus and (role or not crit.get("roles")):
        return "yes"
    return "maybe"


def score(vac: Vacancy, crit: Criteria) -> tuple[Verdict, list[Reason]]:
    data = vac.get("data") or {}
    title, text = vac.get("title") or "", vac.get("text") or ""
    fmt = [x for x in (vac.get("format") or "").split(",") if x]
    acc = vac.get("accredited")
    role = _role_in_title(title, crit)
    plus, stack, matched = _plus_and_stack(title, text, crit)
    reasons = [
        *_format_reasons(fmt, (vac.get("city") or "").strip(), crit),
        *_accreditation_reasons(acc),
        *_salary_reasons(data, crit),
        *_stop_word_reasons(title, text, crit),
        *_title_stop_reasons(title, crit),
        *_role_reasons(role, crit),
        *_page_reasons(text, data),
        *matched,
        *_coverage_reasons(text, plus, stack, crit),
    ]
    verdict = _verdict(reasons, acc, "remote" in fmt, plus, role, crit)
    reasons.sort(key=lambda r: "-?+".index(r[0]))
    return verdict, reasons


def vac_from_row(row: sqlite3.Row) -> Vacancy:
    try:
        data = json.loads(row["data"] or "{}")
    except ValueError:
        data = {}
    return {
        "title": row["title"],
        "text": row["text"] or "",
        "format": row["format"] or "",
        "city": row["city"] or "",
        "accredited": row["accredited"],
        "data": data,
    }


def rescore_all(db: sqlite3.Connection) -> int:
    crit = load_criteria(db)
    rows = db.execute(
        "SELECT v.* FROM vacancies v LEFT JOIN applications a ON a.vacancy_id = v.id WHERE a.id IS NULL"
    ).fetchall()
    with db:
        for r in rows:
            verdict, reasons = score(vac_from_row(r), crit)
            db.execute(
                "UPDATE vacancies SET verdict = ?, reasons = ? WHERE id = ?",
                (verdict, json.dumps(reasons, ensure_ascii=False), r["id"]),
            )
    return len(rows)
