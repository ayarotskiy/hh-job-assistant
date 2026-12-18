import html as html_lib
import re

import pytest

import hh
from helpers import fixture_text


def assert_three_cards(cards):
    assert [c["hh_id"] for c in cards] == ["90000001", "90000002", "90000003"]
    a, b, c = cards
    assert a["title"] == "Lead PHP разработчик (AI)"
    assert a["company"] == "Тестовая компания Один"
    assert (a["salary"]["from"], a["salary"]["to"], a["salary"]["currency"], a["salary"]["gross"]) == (
        350000,
        450000,
        "RUR",
        False,
    )
    assert (a["format"], a["accredited"], a["applied"], a["city"]) == ("remote", 1, False, "Москва")
    assert (b["salary"]["to"], b["salary"]["gross"], b["format"]) == (200000, True, "office")
    assert b["accredited"] is None
    assert c["company"] == "Три & Ко"
    assert c["salary"]["from"] is None
    assert c["applied"]


class TestSearch:
    def test_initial_state(self):
        assert_three_cards(hh.parse_search(fixture_text("search.html")))

    def test_initial_state_escaped(self):
        # Живой hh (01.12.2026) кладёт JSON в <template> экранированным.
        src = fixture_text("search.html")
        m = re.search(r'(<template[^>]*id="HH-Lux-InitialState"[^>]*>)(.*?)(</template>)', src, re.S)
        esc = src[: m.start()] + m.group(1) + html_lib.escape(m.group(2)) + m.group(3) + src[m.end() :]
        assert_three_cards(hh.parse_search(re.sub(r'data-qa="vacancy-serp__vacancy"', 'data-qa="x"', esc)))

    def test_dom_fallback(self):
        html = re.sub(r"<template.*?</template>", "", fixture_text("search.html"), flags=re.S)
        assert "HH-Lux" not in html
        assert_three_cards(hh.parse_search(html))

    def test_garbage_gives_clear_error(self):
        with pytest.raises(hh.ParseError) as exc:
            hh.parse_search("<html><body>мусор</body></html>")
        assert "не найдено ни одной карточки" in str(exc.value)
        with pytest.raises(hh.ParseError):
            hh.parse_search("")


class TestVacancy:
    def test_parse(self):
        v = hh.parse_vacancy(fixture_text("vacancy.html"))
        assert v["hh_id"] == "90000001"
        assert v["title"] == "Lead PHP разработчик (AI)"
        assert (v["format"], v["accredited"], v["city"]) == ("remote", 1, "Москва")
        assert v["salary"]["to"] == 450000
        assert "Symfony и PHP 8\nОпыт с Claude Code и LLM" in v["text"]
        assert "<" not in v["text"]
        assert "не из скрипта" not in v["text"]

    def test_id_from_url_when_no_canonical(self):
        html = re.sub(r"<link[^>]*>", "", fixture_text("vacancy.html"))
        assert hh.parse_vacancy(html, "https://hh.ru/vacancy/777000111?x=1")["hh_id"] == "777000111"

    def test_garbage_gives_clear_error(self):
        with pytest.raises(hh.ParseError) as exc:
            hh.parse_vacancy("<html>мусор</html>")
        assert "vacancy-title" in str(exc.value)


class TestBlock:
    def test_by_url(self):
        assert hh.detect_block("https://hh.ru/account/captcha?backurl=/", "") == "captcha"
        assert hh.detect_block("https://hh.ru/account/login?backurl=/", "") == "login"

    def test_by_html(self):
        assert hh.detect_block("https://hh.ru/search/vacancy", fixture_text("captcha.html")) == "captcha"
        assert hh.detect_block("https://hh.ru/search/vacancy", fixture_text("login.html")) == "login"

    def test_forbidden_vacancy_is_not_login(self):
        html = fixture_text("vacancy_forbidden.html")
        assert hh.detect_block("https://hh.ru/vacancy/140037760", html) is None
        assert hh.vacancy_unavailable(html)
        assert not hh.vacancy_unavailable(fixture_text("vacancy.html"))

    def test_normal_pages_are_not_blocked(self):
        for name in ("search.html", "vacancy.html"):
            assert hh.detect_block("https://hh.ru/search/vacancy", fixture_text(name)) is None


class TestSalary:
    def test_variants(self):
        s = hh.parse_salary("от\xa0100 000 до 150 000 $ до вычета налогов")
        assert (s["from"], s["to"], s["currency"], s["gross"]) == (100000, 150000, "USD", True)
        s = hh.parse_salary("200 000 – 300 000 руб.")
        assert (s["from"], s["to"], s["currency"]) == (200000, 300000, "RUR")
        assert hh.parse_salary("")["from"] is None
