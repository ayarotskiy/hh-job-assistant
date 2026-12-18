import gzip
import http.client
import json
import os
from datetime import UTC, datetime, timedelta

import pytest

import store
from helpers import EXT, SEARCH_URL, fixture_text, snap, vac

pytestmark = pytest.mark.usefixtures("seeded")


def test_api_snapshot_from_extension_origin_and_form_still_403(client):
    r = snap(client, "search", SEARCH_URL, fixture_text("search.html"))
    out = r.json()
    assert (r.status, out["ok"], out["items"]) == (200, True, 3)
    r = client.post_form("/a/1/status", {"status": "offer"}, {"Origin": "https://evil.example"})
    assert r.status == 403


def test_big_body_accepted(client):
    html = fixture_text("search.html") + "<!--" + "x" * 1_000_000 + "-->"
    r = snap(client, "search", SEARCH_URL, html)
    assert (r.status, r.json()["ok"]) == (200, True)
    c = http.client.HTTPConnection("127.0.0.1", client.port, timeout=10)
    c.putrequest("POST", "/api/snapshot")
    c.putheader("Content-Length", "6000000")
    c.endheaders()
    assert c.getresponse().status == 413


def test_search_creates_vacancies_with_verdicts_and_raw_snapshot(db, client, tmp_path):
    snap(client, "search", SEARCH_URL, fixture_text("search.html"))
    a, b, c = vac(db, "90000001"), vac(db, "90000002"), vac(db, "90000003")
    assert (a["verdict"], a["accredited"], a["source"], a["format"]) == ("maybe", 1, "search", "remote")
    assert (b["verdict"], c["verdict"]) == ("no", "maybe")
    reasons = json.loads(b["reasons"])
    assert any(r[0] == "-" for r in reasons)
    assert any("только по карточке" in r[1] for r in json.loads(a["reasons"]))
    sid = db.execute("SELECT id, file FROM snapshots").fetchone()
    with gzip.open(sid["file"], "rb") as fh:
        assert "HH-Lux-InitialState" in fh.read().decode()
    assert sid["file"].startswith(str(tmp_path / "snapshots"))
    body = client.get("/").text
    assert "Тестовая компания Один" in body
    assert "Отсеяно правилами (1)" in body


def test_vacancy_page_enriches_and_scores(db, client):
    snap(client, "search", SEARCH_URL, fixture_text("search.html"))
    out = snap(client, "vacancy", "https://hh.ru/vacancy/90000001", fixture_text("vacancy.html")).json()
    assert out["items"] == 1
    v = vac(db, "90000001")
    assert v["checked_at"]
    assert "Symfony" in v["text"]
    assert v["verdict"] == "no"  # в тексте фикстуры есть стоп-слово Android
    assert any("Android" in r[1] for r in json.loads(v["reasons"]))
    client.post_form("/criteria", {"crit_stop_words": ""})
    assert vac(db, "90000001")["verdict"] == "yes"


def test_imported_vacancy_not_duplicated_or_overwritten(db, client):
    html = fixture_text("search.html").replace("90000001", "100").replace("Lead PHP разработчик (AI)", "Другое имя")
    snap(client, "search", SEARCH_URL, html)
    assert db.execute("SELECT count(*) FROM vacancies WHERE hh_id = '100'").fetchone()[0] == 1
    v = vac(db, "100")
    assert (v["company"], v["title"], v["source"]) == ("Альфа <b>", "Lead", "import")
    assert v["last_seen_at"]
    assert "Альфа" not in client.get("/").text


def test_forbidden_vacancy_skipped_without_block(db, client):
    snap(client, "search", SEARCH_URL, fixture_text("search.html"))
    r = snap(client, "vacancy", "https://hh.ru/vacancy/90000001", fixture_text("vacancy_forbidden.html"), status=403)
    out = r.json()
    assert (r.status, out["result"], out["stop"]) == (200, "http_error", False)
    assert "закрыта работодателем" in out["error"]
    assert vac(db, "90000001")["checked_at"]
    assert db.execute("SELECT 1 FROM settings WHERE key = 'hh_block'").fetchone() is None


def test_parse_error_is_recorded(client):
    r = snap(client, "search", SEARCH_URL, "<html>мусор</html>")
    out = r.json()
    assert (r.status, out["result"], out["stop"]) == (200, "parse_error", False)
    assert "не найдено ни одной карточки" in out["error"]
    body = client.get("/").text
    assert "parse_error" in body
    assert f"/snapshots/{out['id']}" in body


def test_captcha_blocks_until_resume(client):
    out = snap(
        client, "search", SEARCH_URL, fixture_text("captcha.html"), final_url="https://hh.ru/account/captcha?backurl=x"
    ).json()
    assert (out["stop"], out["result"]) == (True, "captcha")
    nxt = client.get("/api/next").json()
    assert (nxt["stop"], nxt["task"], nxt["reason"]) == (True, None, "captcha")
    assert "реши капчу" in client.get("/").text
    r = client.post_form("/hh/resume", {})
    assert (r.status, r.location) == (303, "/")
    assert not client.get("/api/next").json()["stop"]


def test_login_and_extension_block_report(db, client):
    snap(client, "search", SEARCH_URL, fixture_text("login.html"))
    assert json.loads(store.get_setting(db, "hh_block"))["reason"] == "login"
    client.post_form("/hh/resume", {})
    r = client.post_json("/api/block", {"reason": "captcha", "url": SEARCH_URL}, EXT)
    assert (r.status, r.json()["stop"]) == (200, True)
    assert client.get("/api/next").json()["stop"]
    client.post_form("/hh/resume", {})
    out = client.post_json("/api/block", {"reason": "network", "error": "Failed to fetch"}, EXT).json()
    assert not out["stop"]
    assert not client.get("/api/next").json()["stop"]


def test_api_rejects_bad_input(client):
    assert client.post_json("/api/snapshot", {"kind": "x", "html": "a"}, EXT).status == 400
    assert client.post_json("/api/nope", {}, EXT).status == 404


def test_snapshots_page_and_raw_text_plain(client):
    snap(client, "search", SEARCH_URL, fixture_text("search.html"))
    assert "/snapshots/1" in client.get("/snapshots").text
    r = client.get("/snapshots/1")
    assert r.status == 200
    assert r.headers.get("Content-Type").startswith("text/plain")
    assert r.headers.get("X-Content-Type-Options") == "nosniff"
    assert "<template" in r.text
    assert client.get("/snapshots/999").status == 404


def test_old_snapshots_pruned(db, client):
    snap(client, "search", SEARCH_URL, fixture_text("search.html"))
    old = (datetime.now(UTC) - timedelta(days=15)).isoformat(timespec="seconds")
    path = db.execute("SELECT file FROM snapshots").fetchone()[0]
    with db:
        db.execute("UPDATE snapshots SET at = ?", (old,))
    snap(client, "search", SEARCH_URL, fixture_text("search.html"))
    assert db.execute("SELECT count(*) FROM snapshots").fetchone()[0] == 1
    assert not os.path.exists(path)
