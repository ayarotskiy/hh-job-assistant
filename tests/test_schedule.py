from datetime import UTC, timedelta

import pytest

import snapshots
import store
from helpers import SEARCH_URL, fixture_text, noon_nsk, pin, snap

pytestmark = pytest.mark.usefixtures("seeded")


def test_next_schedule(db, client):
    at = noon_nsk()
    assert snapshots.api_next(db, at)["task"] == {"kind": "search", "url": SEARCH_URL}
    night = at.astimezone(store.TZ).replace(hour=3).astimezone(UTC)
    assert snapshots.api_next(db, night)["task"] is None
    assert snapshots.api_next(db, night, manual=True)["task"] == {"kind": "search", "url": SEARCH_URL}
    snap(client, "search", SEARCH_URL, fixture_text("search.html"))
    pin(db, at)
    # поиск уже снят: теперь вакансии без страницы, не «нет» по карточке, старые первыми
    t = snapshots.api_next(db, at)["task"]
    assert t == {"kind": "vacancy", "url": "https://hh.ru/vacancy/90000001"}
    snap(client, "vacancy", t["url"], fixture_text("vacancy.html"))
    pin(db, at)
    assert snapshots.api_next(db, at)["task"] == {"kind": "vacancy", "url": "https://hh.ru/vacancy/90000003"}
    snap(client, "vacancy", "https://hh.ru/vacancy/90000003", "<html>мусор</html>")  # не разобралась — не повторять
    pin(db, at)
    assert snapshots.api_next(db, at)["task"] is None
    # через 8 часов поиск снова в очереди
    later = at + timedelta(hours=8)
    assert snapshots.api_next(db, later)["task"]["kind"] == "search"


def test_next_vacancy_limit(db, client):
    at = noon_nsk()
    store.set_setting(db, "search_urls", "")
    with db:
        for i in range(snapshots.VACANCIES_PER_WINDOW + 5):
            db.execute(
                "INSERT INTO vacancies(hh_id, company, title, source, created_at, seen_at, last_seen_at,"
                " verdict) VALUES (?, 'c', 't', 'search', ?, ?, ?, 'maybe')",
                (str(5000000 + i), store.now(), store.now(), store.now()),
            )
    for i in range(snapshots.VACANCIES_PER_WINDOW):
        t = snapshots.api_next(db, at)["task"]
        assert t["url"] == f"https://hh.ru/vacancy/{5000000 + i}"
        snap(client, "vacancy", t["url"], fixture_text("vacancy.html").replace("90000001", str(5000000 + i)))
        pin(db, at)
    assert snapshots.api_next(db, at)["task"] is None
