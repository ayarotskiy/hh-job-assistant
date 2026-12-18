import pytest

import store
from helpers import SEARCH_URL, fixture_text, snap, vac

pytestmark = pytest.mark.usefixtures("seeded")


def test_pages_render_and_escape(client):
    for p in ("/", "/funnel", "/a/1", "/new", "/facts", "/criteria", "/snapshots", "/static/app.css"):
        assert client.get(p).status == 200, p
    body = client.get("/funnel").text
    assert "Альфа &lt;b&gt;" in body
    assert "Альфа <b>" not in body
    assert "В работе" in body
    assert "В работе" not in client.get("/").text
    assert client.get("/a/999").status == 404


def test_status_change_writes_event(db, client):
    r = client.post_form("/a/1/status", {"status": "invited", "note": "звонок в пятницу"})
    assert (r.status, r.location) == (303, "/a/1")
    row = db.execute("SELECT status FROM applications WHERE id = 1").fetchone()
    assert row["status"] == "invited"
    ev = db.execute("SELECT text FROM events WHERE application_id = 1 ORDER BY id DESC").fetchone()
    assert ev["text"] == "приглашение: звонок в пятницу"
    assert client.post_form("/a/1/status", {"status": "bogus"}).status == 400


def test_foreign_origin_rejected(db, client):
    r = client.post_form("/a/1/status", {"status": "offer"}, {"Origin": "https://evil.example"})
    assert r.status == 403
    assert db.execute("SELECT status FROM applications WHERE id = 1").fetchone()[0] == "sent"


def test_new_from_link_and_duplicate(db, client):
    f = {"hh": "https://hh.ru/vacancy/139000555?from=x", "company": "Дельта", "title": "Lead", "status": "sent"}
    r = client.post_form("/new", f)
    assert r.status == 303
    aid = int(r.location.rsplit("/", 1)[1])
    row = db.execute(
        "SELECT a.applied_at, v.hh_id FROM applications a JOIN vacancies v ON v.id = a.vacancy_id WHERE a.id = ?",
        (aid,),
    ).fetchone()
    assert row["hh_id"] == "139000555"
    assert row["applied_at"]
    assert client.post_form("/new", f).status == 400


def test_edit_and_facts(db, client):
    client.post_form("/a/2/edit", {"next_step": "написать в чат", "notes": "n", "accredited": "1"})
    row = db.execute(
        "SELECT a.next_step, v.accredited FROM applications a JOIN vacancies v ON v.id = a.vacancy_id WHERE a.id = 2"
    ).fetchone()
    assert (row["next_step"], row["accredited"]) == ("написать в чат", 1)
    client.post_form("/facts", {"topic": "Город", "text": "Новосибирск"})
    client.post_form("/facts/1", {"op": "delete"})
    topics = [x[0] for x in db.execute("SELECT topic FROM facts")]
    assert topics == ["Город"]


def test_portal_link(client, monkeypatch):
    monkeypatch.setenv("PORTAL_URL", "https://portal.example")
    assert "← Портал" in client.get("/", {"Remote-Groups": "admin"}).text
    assert "← Портал" not in client.get("/", {"Remote-Groups": "jobs"}).text


def test_take_and_skip(db, client):
    snap(client, "search", SEARCH_URL, fixture_text("search.html"))
    a, c = vac(db, "90000001"), vac(db, "90000003")
    r = client.post_form(f"/v/{a['id']}/take", {})
    assert r.status == 303
    aid = int(r.location.rsplit("/", 1)[1])
    row = db.execute("SELECT status FROM applications WHERE id = ?", (aid,)).fetchone()
    assert row["status"] == "draft"
    ev = db.execute("SELECT text FROM events WHERE application_id = ?", (aid,)).fetchone()
    assert ev["text"] == "добавлено из подбора"
    r = client.post_form(f"/v/{c['id']}/skip", {"reason": "стек не тот"})
    assert (r.status, r.location) == (303, "/")
    row = db.execute(
        "SELECT a.status, e.text FROM applications a JOIN events e ON e.application_id = a.id WHERE a.vacancy_id = ?",
        (c["id"],),
    ).fetchone()
    assert (row["status"], row["text"]) == ("skipped", "не откликаемся: стек не тот")
    body = client.get("/").text
    assert "Тестовая компания Один" not in body
    assert "Три &amp; Ко" not in body
    assert client.post_form("/v/9999/take", {}).status == 404


def test_criteria_validation_and_rescore(db, client):
    r = client.post_form("/criteria", {"search_urls": "https://evil.example/search"})
    assert r.status == 400
    assert "не с hh.ru" in r.text
    r = client.post_form("/criteria", {"crit_min_salary": "400 000", "search_urls": SEARCH_URL})
    assert r.status == 303
    assert store.get_setting(db, "crit_min_salary") == "400000"
