"""Разбор страниц hh.ru: поиск и вакансия. Только стандартная библиотека.

parse_search(html) -> список карточек, parse_vacancy(html) -> одна вакансия,
detect_block(final_url, html) -> 'captcha' | 'login' | None,
vacancy_unavailable(html) -> вакансия закрыта работодателем от посторонних.
Не разобралось — ParseError с причиной словами (она попадает в snapshots.error).
"""

from __future__ import annotations

import html as _html
import json
import re
from collections.abc import Iterable, Iterator
from html.parser import HTMLParser
from typing import Any, NotRequired, TypedDict

VOID = {"meta", "link", "br", "img", "input", "hr", "area", "base", "col", "source", "wbr"}
BLOCK = {"p", "div", "li", "ul", "ol", "br", "h1", "h2", "h3", "h4", "h5", "h6", "section", "tr"}


class ParseError(Exception):
    pass


# Функциональная форма: `from` — зарезервированное слово, как ключ класса его не объявить.
Salary = TypedDict(
    "Salary", {"text": str, "from": int | None, "to": int | None, "currency": str | None, "gross": bool | None}
)


class Card(TypedDict):
    hh_id: str | None
    url: str
    title: str
    company: str
    salary: Salary
    city: str
    format: str
    accredited: int | None
    applied: bool
    experience: str
    text: NotRequired[str]


# ---------- блокировка ----------

# Закрытая вакансия: hh отвечает 403 и рисует рядом форму входа, хотя пользователь
# залогинен. Это не блок — вакансию пропускаем, остальное снимаем дальше.
UNAVAILABLE = "Вам недоступна эта вакансия"


def vacancy_unavailable(html: str | None) -> bool:
    return UNAVAILABLE in (html or "")


def detect_block(final_url: str | None, html: str | None) -> str | None:
    url = final_url or ""
    if "/account/captcha" in url:
        return "captcha"
    if "/account/login" in url:
        return "login"
    h = html or ""
    if re.search(r'data-qa="[^"]*captcha', h) or re.search(r'<form[^>]+action="[^"]*/account/captcha', h):
        return "captcha"
    if vacancy_unavailable(h):
        return None
    if re.search(r'data-qa="(?:account-login-form|login-input-username)"', h) or re.search(
        r'<form[^>]+action="[^"]*/account/login', h
    ):
        return "login"
    return None


# ---------- мини-DOM ----------


class Node:
    __slots__ = ("attrs", "children", "parent", "tag")
    tag: str
    attrs: dict[str, str]
    children: list[Node | str]
    parent: Node | None

    def __init__(self, tag: str, attrs: Iterable[tuple[str, str]] | None = None, parent: Node | None = None) -> None:
        self.tag, self.attrs, self.children, self.parent = tag, dict(attrs or {}), [], parent


class _Builder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = Node("#root")
        self.cur = self.root
        self.skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        n = Node(tag, [(k, v or "") for k, v in attrs], self.cur)
        self.cur.children.append(n)
        if tag in VOID:
            return
        if tag in ("script", "style"):
            self.skip += 1
        self.cur = n

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.cur.children.append(Node(tag, [(k, v or "") for k, v in attrs], self.cur))

    def handle_endtag(self, tag: str) -> None:
        if tag in VOID:
            return
        n = self.cur
        while n is not self.root and n.tag != tag:
            assert n.parent is not None  # у всех узлов, кроме корня, есть родитель
            n = n.parent
        if n is self.root:
            return
        if tag in ("script", "style"):
            self.skip = max(0, self.skip - 1)
        assert n.parent is not None  # у всех узлов, кроме корня, есть родитель
        self.cur = n.parent

    def handle_data(self, data: str) -> None:
        if not self.skip:
            self.cur.children.append(data)


def build(html: str | None) -> Node:
    b = _Builder()
    b.feed(html or "")
    b.close()
    return b.root


def walk(node: Node) -> Iterator[Node]:
    for c in node.children:
        if isinstance(c, Node):
            yield c
            yield from walk(c)


def by_qa(node: Node, name: str) -> Node | None:
    return next((n for n in walk(node) if n.attrs.get("data-qa") == name), None)


def by_qa_prefix(node: Node, prefix: str) -> list[Node]:
    return [n for n in walk(node) if n.attrs.get("data-qa", "").startswith(prefix)]


def _collect(node: Node, out: list[str]) -> None:
    for c in node.children:
        if isinstance(c, str):
            out.append(c)
        else:
            if c.tag in BLOCK:
                out.append("\n")
            _collect(c, out)
            if c.tag in BLOCK:
                out.append("\n")


def text_of(node: Node | None) -> str:
    """Текст без тегов: одна строка, пробелы схлопнуты."""
    if node is None:
        return ""
    out: list[str] = []
    _collect(node, out)
    return norm(" ".join("".join(out).split("\n")))


def block_text(node: Node | None) -> str:
    """Текст без тегов, абзацы и пункты списков — отдельными строками."""
    if node is None:
        return ""
    out: list[str] = []
    _collect(node, out)
    lines = [norm(x) for x in "".join(out).split("\n")]
    return "\n".join(x for x in lines if x)


def norm(s: str | None) -> str:
    """Пробелы схлопнуты; неразрывный (U+00A0) и узкий неразрывный (U+202F, им hh делит разряды) — обычные."""
    return re.sub(r"\s+", " ", (s or "").replace("\xa0", " ").replace("\u202f", " ")).strip()


# ---------- зарплата и форматы ----------

CURRENCY = (
    ("RUR", ("₽", "руб", "rur", "rub")),
    ("USD", ("$", "usd")),
    ("EUR", ("€", "eur")),
    ("KZT", ("₸", "kzt", "тенге")),
)


def parse_salary(text: str | None) -> Salary:
    t = norm(text)
    res: Salary = {"text": t, "from": None, "to": None, "currency": None, "gross": None}
    if not t:
        return res
    low = t.lower()

    def num(s: str) -> int:
        return int(re.sub(r"\D", "", s))

    for key, val in re.findall(r"(от|до)\s*(\d[\d ]*)", low):
        if key == "от":
            res["from"] = num(val)
        else:
            res["to"] = num(val)
    if res["from"] is None and res["to"] is None:
        m = re.search(r"(\d[\d ]*)\s*[–—-]\s*(\d[\d ]*)", low)
        if m:
            res["from"], res["to"] = num(m.group(1)), num(m.group(2))
        else:
            m = re.search(r"\d[\d ]*", low)
            if m:
                res["from"] = res["to"] = num(m.group(0))
    for code, marks in CURRENCY:
        if any(x in low for x in marks):
            res["currency"] = code
            break
    if "до вычета" in low:
        res["gross"] = True
    elif "на руки" in low:
        res["gross"] = False
    return res


def salary_from_numbers(lo: int | None, hi: int | None, currency: str | None, gross: bool | None) -> Salary:
    cur = "RUR" if currency == "RUB" else currency
    parts = []
    if lo:
        parts.append(f"от {lo:,}".replace(",", " "))
    if hi:
        parts.append(f"до {hi:,}".replace(",", " "))
    return {
        "text": " ".join(parts) + (f" {cur}" if parts and cur else ""),
        "from": lo or None,
        "to": hi or None,
        "currency": cur,
        "gross": gross,
    }


def formats_from_words(words: Iterable[str]) -> str:
    out = set()
    for w in words:
        w = w.lower()
        if "remote" in w or "удал" in w:
            out.add("remote")
        elif "hybrid" in w or "гибрид" in w:
            out.add("hybrid")
        elif "site" in w or "office" in w or "офис" in w or "на месте" in w:
            out.add("office")
    return ",".join(sorted(out))


def vacancy_id(s: str | None) -> str | None:
    m = re.search(r"/vacancy/(\d+)", s or "")
    return m.group(1) if m else None


# ---------- поиск ----------


def _initial_state(html: str) -> Any:
    m = re.search(r'<template[^>]*id="HH-Lux-InitialState"[^>]*>(.*?)</template>', html, re.S)
    if not m:
        return None
    raw = m.group(1)
    # hh кладёт JSON в <template> экранированным (&quot; и т. п.) — проверено на живом снимке 01.12.2026.
    for text in (raw, _html.unescape(raw)):
        try:
            return json.loads(text)
        except ValueError:
            continue
    return None


def _find_cards(obj: Any) -> list[dict[str, Any]] | None:
    if isinstance(obj, dict):
        v = obj.get("vacancies")
        if isinstance(v, list) and v and all(isinstance(x, dict) and "vacancyId" in x for x in v):
            return v
        for x in obj.values():
            r = _find_cards(x)
            if r:
                return r
    elif isinstance(obj, list):
        for x in obj:
            r = _find_cards(x)
            if r:
                return r
    return None


def _card_from_json(c: dict[str, Any]) -> Card:
    comp = c.get("compensation") or {}
    company = c.get("company") or {}
    sal = (
        salary_from_numbers(comp.get("from"), comp.get("to"), comp.get("currencyCode"), comp.get("gross"))
        if comp and not comp.get("noCompensation")
        else parse_salary("")
    )
    fmt = formats_from_words(
        [str(x.get("workFormatsElement", "")) if isinstance(x, dict) else str(x) for x in c.get("workFormats") or []]
    )
    hid = str(c["vacancyId"])
    return {
        "hh_id": hid,
        "url": f"https://hh.ru/vacancy/{hid}",
        "title": norm(c.get("name")),
        "company": norm(company.get("name") or company.get("visibleName")),
        "salary": sal,
        "city": norm((c.get("area") or {}).get("name")),
        "format": fmt,
        "accredited": 1 if company.get("accreditedITEmployer") else None,
        "applied": any("RESPOND" in str(x).upper() for x in c.get("userLabels") or []),
        "experience": norm((c.get("workExperience") or "") if isinstance(c.get("workExperience"), str) else ""),
    }


def _card_from_dom(n: Node) -> Card | None:
    a = by_qa(n, "serp-item__title")
    link = (
        a
        if a is not None and a.attrs.get("href")
        else next((x for x in walk(n) if x.tag == "a" and vacancy_id(x.attrs.get("href"))), None)
    )
    hid = vacancy_id(link.attrs.get("href")) if link is not None else None
    if not hid:
        return None
    fmt = formats_from_words(
        [x.attrs["data-qa"].rsplit("-", 1)[1] for x in by_qa_prefix(n, "vacancy-label-work-schedule-")]
    )
    exp = by_qa_prefix(n, "vacancy-serp__vacancy-work-experience")
    text_all = text_of(n)
    return {
        "hh_id": hid,
        "url": f"https://hh.ru/vacancy/{hid}",
        "title": text_of(a if a is not None else link),
        "company": text_of(by_qa(n, "vacancy-serp__vacancy-employer-text")),
        "salary": parse_salary(text_of(by_qa(n, "vacancy-serp__vacancy-compensation"))),
        "city": text_of(by_qa(n, "vacancy-serp__vacancy-address")),
        "format": fmt,
        "accredited": 1
        if by_qa_prefix(n, "vacancy-serp__vacancy-accredit") or by_qa_prefix(n, "vacancy-label-it-accred")
        else None,
        "applied": bool(by_qa_prefix(n, "vacancy-serp__vacancy_responded")) or "Вы откликались" in text_all,
        "experience": text_of(exp[0]) if exp else "",
    }


def _json_cards(html: str) -> list[Card]:
    """Карточки из HH-Lux-InitialState; пусто, если состояния нет или в нём нет вакансий."""
    state = _initial_state(html)
    raw: list[dict[str, Any]] | None = None
    if isinstance(state, dict):
        vsr = state.get("vacancySearchResult")
        if isinstance(vsr, dict) and isinstance(vsr.get("vacancies"), list):
            raw = [x for x in vsr["vacancies"] if isinstance(x, dict) and "vacancyId" in x]
    if not raw and state is not None:
        raw = _find_cards(state)
    return [_card_from_json(c) for c in raw] if raw else []


def _dom_cards(html: str) -> list[Card]:
    """Запасной путь: карточки из разметки data-qa=vacancy-serp__vacancy."""
    cards: list[Card] = []
    for n in walk(build(html)):
        if re.fullmatch(r"vacancy-serp__vacancy(_\w+)?", n.attrs.get("data-qa", "")):
            c = _card_from_dom(n)
            if c:
                cards.append(c)
    return cards


def parse_search(html: str | None) -> list[Card]:
    if not html or not html.strip():
        raise ParseError("пустая страница поиска")
    cards = _json_cards(html) or _dom_cards(html)
    if not cards:
        if "ничего не найдено" in html.lower() or 'data-qa="vacancy-serp__results"' in html:
            return []
        raise ParseError(
            "на странице поиска не найдено ни одной карточки: нет HH-Lux-InitialState "
            "и нет блоков data-qa=vacancy-serp__vacancy (вёрстка hh изменилась?)"
        )
    bad = [c for c in cards if not c["title"]]
    if bad:
        raise ParseError(f"у карточки {bad[0]['hh_id']} не нашлось названия")
    return cards


# ---------- вакансия ----------


def parse_vacancy(html: str | None, url: str | None = None) -> Card:
    if not html or not html.strip():
        raise ParseError("пустая страница вакансии")
    root = build(html)
    title = text_of(by_qa(root, "vacancy-title"))
    if not title:
        raise ParseError(
            "на странице вакансии нет названия (data-qa=vacancy-title): не страница вакансии или вёрстка изменилась"
        )
    desc = block_text(by_qa(root, "vacancy-description"))
    if not desc:
        raise ParseError("на странице вакансии нет описания (data-qa=vacancy-description)")
    hid: str | None = None
    for n in walk(root):
        if n.tag == "link" and n.attrs.get("rel") == "canonical":
            hid = vacancy_id(n.attrs.get("href"))
        if n.tag == "meta" and n.attrs.get("property") == "og:url" and not hid:
            hid = vacancy_id(n.attrs.get("content"))
    hid = hid or vacancy_id(url)
    sal_nodes = by_qa_prefix(root, "vacancy-salary")
    words = [text_of(x) for x in by_qa_prefix(root, "work-formats")]
    words += [x.attrs["data-qa"].rsplit("-", 1)[1] for x in by_qa_prefix(root, "vacancy-label-work-schedule-")]
    exp = by_qa(root, "vacancy-experience")
    loc = by_qa(root, "vacancy-view-location") or by_qa(root, "vacancy-view-raw-address")
    return {
        "hh_id": hid,
        "url": f"https://hh.ru/vacancy/{hid}" if hid else (url or ""),
        "title": title,
        "company": text_of(by_qa(root, "vacancy-company-name")),
        "salary": parse_salary(text_of(sal_nodes[0]) if sal_nodes else ""),
        "city": text_of(loc),
        "format": formats_from_words(words),
        "accredited": 1
        if by_qa_prefix(root, "vacancy-company-it-accred") or by_qa_prefix(root, "vacancy-label-it-accred")
        else None,
        "applied": "Вы откликались" in text_of(root),
        "experience": text_of(exp),
        "text": desc,
    }
