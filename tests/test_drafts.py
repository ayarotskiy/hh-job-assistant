import json
import re
from datetime import UTC, datetime, timedelta

import pytest

import drafts
import store

DRAFTER = {"Remote-User": "js-draft"}
EXT_USER = {"Remote-User": "js-ext"}


def out_json(letter="Здравствуйте! Пишу по вакансии.", gaps=(), questions=(), fit="шансы средние"):
    return json.dumps(
        {"letter": letter, "gaps": list(gaps), "questions": list(questions), "fit": fit}, ensure_ascii=False
    )


@pytest.fixture
def make_app(db):
    counter = 0

    def make(status="draft", letter="", applied_at=None, notes="", title="Разработчик", text="Требуется Python"):
        nonlocal counter
        counter += 1
        with db:
            vid = db.execute(
                "INSERT INTO vacancies(hh_id, company, title, salary, source, created_at, url, format, city, text)"
                " VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    f"90000{counter}",
                    f"Фирма {counter}",
                    title,
                    "300 000",
                    "manual",
                    store.now(),
                    f"https://hh.ru/vacancy/90000{counter}",
                    "remote",
                    "Москва",
                    text,
                ),
            ).lastrowid
            return db.execute(
                "INSERT INTO applications(vacancy_id, status, applied_at, letter, notes, updated_at)"
                " VALUES (?,?,?,?,?,?)",
                (vid, status, applied_at, letter, notes, store.now()),
            ).lastrowid

    return make


def enqueue(db, aid):
    with store.LOCK, db:
        return drafts.enqueue(db, aid)


def take(db):
    return drafts.take_next(db)


def draft(db, did):
    return db.execute("SELECT * FROM drafts WHERE id = ?", (did,)).fetchone()


def result(db, did, payload):
    return drafts.apply_result(db, did, payload)


def set_age(db, did, minutes):
    old = (datetime.now(UTC) - timedelta(minutes=minutes)).isoformat(timespec="seconds")
    with db:
        db.execute("UPDATE drafts SET started_at = ? WHERE id = ?", (old, did))


def running(db, make_app, **kw):
    aid = make_app(**kw)
    did = enqueue(db, aid)
    take(db)
    return aid, did


class TestQueue:
    def test_enqueue_no_duplicates(self, db, make_app):
        a = make_app()
        d1 = enqueue(db, a)
        assert d1 is not None
        assert enqueue(db, a) is None
        assert db.execute("SELECT count(*) FROM drafts").fetchone()[0] == 1
        ev = db.execute("SELECT text FROM events WHERE application_id = ?", (a,)).fetchall()
        assert "черновик заказан" in [x["text"] for x in ev]
        take(db)
        assert enqueue(db, a) is None

    def test_next_marks_running_and_takes_oldest(self, db, make_app):
        a, b = make_app(), make_app()
        d1, d2 = enqueue(db, a), enqueue(db, b)
        t1 = take(db)
        assert (t1["id"], t1["application_id"]) == (d1, a)
        assert "Требуется Python" in t1["prompt"]
        assert draft(db, d1)["state"] == "running"
        assert take(db)["id"] == d2
        assert take(db) is None

    def test_stale_running_requeued_and_third_attempt_fails(self, db, make_app):
        a = make_app()
        did = enqueue(db, a)
        take(db)
        set_age(db, did, 5)
        assert take(db) is None
        assert draft(db, did)["state"] == "running"
        for n in (1, 2):
            set_age(db, did, 16)
            t = take(db)
            assert t["id"] == did
            assert draft(db, did)["attempts"] == n
        set_age(db, did, 16)
        assert take(db) is None
        d = draft(db, did)
        assert (d["state"], d["attempts"]) == ("failed", 3)
        assert d["error"] == "исполнитель трижды не вернул результат"


class TestContext:
    def test_context_contents(self, db, make_app):
        with db:
            db.execute("INSERT INTO facts(topic, text, updated_at) VALUES ('Стек', 'Python 8 лет', ?)", (store.now(),))
            db.execute("INSERT INTO facts(topic, text, updated_at) VALUES ('Формат', 'удалённо', ?)", (store.now(),))
            store.set_setting(db, "criteria", "только удалёнка")
            store.set_setting(db, "crit_stop_words", "C#\n.NET")
        a = make_app(notes="знакомый в команде", letter="Старый вариант письма")
        did = enqueue(db, a)
        take(db)
        result(db, did, {"ok": True, "output": out_json(questions=["Есть ли опыт с Kafka?"])})
        drafts_ctx_save = drafts.save_answers(db, a, ["Да, два года"])
        assert drafts_ctx_save is not None
        ctx = drafts.build_context(db, a)
        assert ctx["vacancy"]["title"] == "Разработчик"
        assert len(ctx["facts"]) == 2
        assert "только удалёнка" in ctx["criteria"]
        assert "C#; .NET" in ctx["criteria"]
        assert ctx["notes"] == "знакомый в команде"
        assert ctx["prev_letter"] == "Старый вариант письма"
        assert ctx["answers"] == [("Есть ли опыт с Kafka?", "Да, два года")]
        prompt = drafts.build_prompt(ctx)
        for s in (
            "Python 8 лет",
            "удалённо",
            "знакомый в команде",
            "Старый вариант письма",
            "Есть ли опыт с Kafka? — Да, два года",
            "Требуется Python",
            "только удалёнка",
        ):
            assert s in prompt

    def test_samples_limit_and_filter(self, db, make_app):
        for i in range(7):
            make_app(status="sent", letter=f"Образец {i}", applied_at=f"2026-11-{10 + i}")
        make_app(status="draft", letter="Черновик не образец")
        make_app(status="skipped", letter="Пропущенное не образец")
        make_app(status="sent", letter="", applied_at="2026-11-30")
        cur = make_app(status="sent", letter="Само письмо", applied_at="2026-11-29")
        s = drafts.build_context(db, cur)["samples"]
        assert s == [f"Образец {i}" for i in (6, 5, 4, 3, 2)]


class TestParse:
    def test_variants(self):
        want = {"letter": "Привет", "fit": "ок", "gaps": ["нет Go"], "questions": []}
        raw = json.dumps({"letter": "Привет", "gaps": ["нет Go"], "questions": [], "fit": "ок"}, ensure_ascii=False)
        assert drafts.parse_output(raw) == want
        assert drafts.parse_output(f"```json\n{raw}\n```") == want
        assert drafts.parse_output(f"Вот результат:\n{raw}\nУдачи!") == want

    @pytest.mark.parametrize(
        ("text", "msg"),
        [
            ("просто текст", "модель вернула не JSON: просто текст"),
            ("", "модель вернула не JSON"),
            ('{"letter": ', "модель вернула не JSON"),
            ('{"fit": "x"}', "нет поля letter"),
            ('{"letter": 5}', "letter не строка"),
            ('{"letter": "a", "gaps": "x"}', "gaps не список строк"),
            ('{"letter": "a", "questions": [1]}', "questions не список строк"),
            ('{"letter": "a", "fit": 3}', "fit не строка"),
        ],
    )
    def test_errors(self, text, msg):
        with pytest.raises(ValueError, match=re.escape(msg)):
            drafts.parse_output(text)

    def test_long_garbage_truncated(self):
        with pytest.raises(ValueError, match="не JSON") as exc:
            drafts.parse_output("ы" * 1000)
        assert len(str(exc.value)) < 260


class TestTransitions:
    def test_ready_writes_letter(self, db, make_app):
        a, did = running(db, make_app)
        code, body = result(
            db, did, {"ok": True, "output": out_json(gaps=["нет Go"]), "model": "opus", "cost_usd": 0.12}
        )
        assert (code, body["state"]) == (200, "ready")
        d = draft(db, did)
        assert (d["state"], d["model"], d["cost_usd"]) == ("ready", "opus", 0.12)
        assert json.loads(d["gaps"]) == ["нет Go"]
        letter = db.execute("SELECT letter FROM applications WHERE id = ?", (a,)).fetchone()[0]
        assert letter == "Здравствуйте! Пишу по вакансии."
        ev = [x["text"] for x in db.execute("SELECT text FROM events WHERE application_id = ?", (a,))]
        assert "черновик готов" in ev

    def test_questions_need_input(self, db, make_app):
        a, did = running(db, make_app)
        result(db, did, {"ok": True, "output": out_json(questions=["Какой уровень Go?"])})
        d = draft(db, did)
        assert d["state"] == "needs_input"
        assert json.loads(d["questions"]) == [["Какой уровень Go?", ""]]
        assert d["letter"] == "Здравствуйте! Пишу по вакансии."
        assert db.execute("SELECT letter FROM applications WHERE id = ?", (a,)).fetchone()[0] == ""

    def test_not_ok_and_bad_output_fail(self, db, make_app):
        _, did = running(db, make_app)
        result(db, did, {"ok": False, "error": "таймаут"})
        d = draft(db, did)
        assert (d["state"], d["error"]) == ("failed", "таймаут")
        _, did2 = running(db, make_app)
        result(db, did2, {"ok": True, "output": "я не умею в JSON"})
        d = draft(db, did2)
        assert d["state"] == "failed"
        assert "не JSON" in d["error"]
        assert d["raw"] == "я не умею в JSON"
        _, did3 = running(db, make_app)
        result(db, did3, {"ok": True, "output": out_json(letter="  ")})
        assert draft(db, did3)["state"] == "failed"

    def test_raw_truncated(self, db, make_app):
        _, did = running(db, make_app)
        result(db, did, {"ok": True, "output": "x" * 10000})
        assert len(draft(db, did)["raw"]) == 4096

    def test_not_running_is_409_and_missing_404(self, db, make_app):
        _, did = running(db, make_app)
        assert result(db, did, {"ok": True, "output": out_json()})[0] == 200
        assert result(db, did, {"ok": True, "output": out_json()})[0] == 409
        assert result(db, 999, {"ok": False})[0] == 404
        assert db.execute("SELECT state FROM drafts WHERE id = ?", (did,)).fetchone()[0] == "ready"

    def test_answer_and_redo_then_to_fact(self, db, make_app):
        a, did = running(db, make_app)
        result(db, did, {"ok": True, "output": out_json(questions=["Какой уровень Go?"])})
        new = drafts.save_answers(db, a, ["Читаю код, пишу сервисы"])
        assert new != did
        assert draft(db, new)["state"] == "queued"
        assert json.loads(draft(db, did)["questions"]) == [["Какой уровень Go?", "Читаю код, пишу сервисы"]]
        t = take(db)
        assert t["id"] == new
        assert "Какой уровень Go? — Читаю код, пишу сервисы" in t["prompt"]
        assert drafts.answer_to_fact(db, did, 0)
        f = db.execute("SELECT topic, text FROM facts").fetchall()
        assert [(x["topic"], x["text"]) for x in f] == [("уточнение", "Какой уровень Go? — Читаю код, пишу сервисы")]
        drafts.answer_to_fact(db, did, 0)
        assert db.execute("SELECT count(*) FROM facts").fetchone()[0] == 1
        assert not drafts.answer_to_fact(db, did, 5)

    def test_save_answers_without_draft(self, db, make_app):
        assert drafts.save_answers(db, make_app(), ["x"]) is None


class TestHttp:
    def test_drafter_token_only(self, db, client, make_app):
        a = make_app()
        enqueue(db, a)
        assert client.get("/api/drafts/status", DRAFTER).status == 200
        for h in (EXT_USER, {}):
            for method, path in (("GET", "/api/drafts/next"), ("GET", "/api/drafts/status"), ("POST", "/api/drafts/1")):
                r = client.post_json(path, {"ok": False}, h) if method == "POST" else client.get(path, h)
                assert r.status == 403, (method, path, h)
                assert not r.json()["ok"]
        assert db.execute("SELECT state FROM drafts").fetchone()[0] == "queued"

    def test_next_and_result_over_http(self, db, client, make_app):
        a = make_app()
        did = enqueue(db, a)
        assert client.get("/api/drafts/status", DRAFTER).json()["queued"] == 1
        r = client.get("/api/drafts/next", DRAFTER)
        assert (r.status, r.json()["draft"]["id"]) == (200, did)
        assert client.get("/api/drafts/next", DRAFTER).json() == {"draft": None}
        r = client.post_json(f"/api/drafts/{did}", {"ok": True, "output": out_json()}, DRAFTER)
        assert (r.status, r.json()["state"]) == (200, "ready")
        assert client.post_json(f"/api/drafts/{did}", {"ok": True, "output": out_json()}, DRAFTER).status == 409
        assert client.post_json("/api/drafts/999", {"ok": False}, DRAFTER).status == 404

    def test_drafter_user_setting(self, db, client):
        with db:
            store.set_setting(db, "drafter_user", "other")
        assert client.get("/api/drafts/status", DRAFTER).status == 403
        assert client.get("/api/drafts/status", {"Remote-User": "other"}).status == 200

    def test_extension_api_unchanged(self, client):
        assert client.get("/api/next", EXT_USER).status == 200
        assert client.post_json("/api/block", {"reason": "x"}, EXT_USER).status == 200

    def test_seen_at_updated(self, db, client):
        assert store.get_setting(db, "drafter_seen_at") == ""
        client.get("/api/drafts/status", DRAFTER)
        assert store.get_setting(db, "drafter_seen_at") != ""

    def test_take_enqueues_draft(self, db, client):
        with db:
            vid = db.execute(
                "INSERT INTO vacancies(hh_id, company, title, created_at, verdict, last_seen_at)"
                " VALUES ('777777', 'Новая', 'Dev', ?, 'yes', ?)",
                (store.now(), store.now()),
            ).lastrowid
        assert client.post_form(f"/v/{vid}/take", {}).status == 303
        assert db.execute("SELECT state FROM drafts").fetchone()[0] == "queued"
        client.post_form(f"/v/{vid}/take", {})
        assert db.execute("SELECT count(*) FROM drafts").fetchone()[0] == 1

    def test_forms_and_page(self, db, client, make_app):
        a = make_app()
        assert "Подготовить письмо" in client.get(f"/a/{a}").text
        assert client.post_form(f"/a/{a}/draft", {}).status == 303
        assert client.post_form(f"/a/{a}/draft", {}).status == 303
        assert db.execute("SELECT count(*) FROM drafts").fetchone()[0] == 1
        page = client.get(f"/a/{a}").text
        assert "в очереди с" in page
        assert 'http-equiv="refresh"' in page
        assert client.post_form("/a/999/draft", {}).status == 400

        did = take(db)["id"]
        assert "пишется с" in client.get(f"/a/{a}").text
        result(
            db,
            did,
            {
                "ok": True,
                "output": out_json(
                    letter="Текст <письма>", gaps=["нет Go"], questions=["Какой уровень Go?"], fit="неплохо"
                ),
            },
        )
        page = client.get(f"/a/{a}").text
        assert 'http-equiv="refresh"' not in page
        for s in (
            "Текст &lt;письма&gt;",
            "нет Go",
            "Какой уровень Go?",
            "Ответить и переделать",
            "неплохо",
            "Скопировать письмо",
            "https://hh.ru/vacancy/90000",
            "Отправлено",
        ):
            assert s in page

        assert client.post_form(f"/a/{a}/answers", {"a0": "Пишу сервисы"}).status == 303
        page = client.get(f"/a/{a}").text
        assert "в очереди с" in page
        assert "в факты" in page
        assert client.post_form(f"/a/{a}/fact", {"did": str(did), "i": "0"}).status == 303
        assert db.execute("SELECT count(*) FROM facts WHERE topic = 'уточнение'").fetchone()[0] == 1
        assert client.post_form(f"/a/{a}/fact", {"did": "x", "i": "0"}).status == 400

        did2 = take(db)["id"]
        result(db, did2, {"ok": True, "output": out_json(letter="Финальное письмо")})
        assert "Финальное письмо" in client.get(f"/a/{a}").text
        assert client.post_form(f"/a/{a}/letter", {"letter": "Правленое письмо"}).status == 303
        assert db.execute("SELECT letter FROM applications WHERE id = ?", (a,)).fetchone()[0] == "Правленое письмо"
        assert "Правленое письмо" in client.get(f"/a/{a}").text
        assert client.post_form(f"/a/{a}/status", {"status": "sent"}).status == 303
        assert db.execute("SELECT status FROM applications WHERE id = ?", (a,)).fetchone()[0] == "sent"

    def test_failed_page_and_funnel_mark(self, db, client, make_app):
        a = make_app()
        did = enqueue(db, a)
        take(db)
        result(db, did, {"ok": False, "error": "claude вернул код 3"})
        page = client.get(f"/a/{a}").text
        assert "claude вернул код 3" in page
        assert "Повторить" in page
        assert "письмо не вышло" in client.get("/funnel").text

    def test_static_js(self, client):
        r = client.get("/static/app.js")
        assert r.status == 200
        assert "clipboard" in r.text

    def test_banner(self, db, client, make_app):
        a = make_app()
        assert "исполнитель на компьютере" not in client.get("/").text
        enqueue(db, a)
        for path in ("/", "/funnel"):
            assert "не отвечает" in client.get(path).text
        with db:
            store.set_setting(
                db, "drafter_seen_at", (datetime.now(UTC) - timedelta(minutes=31)).isoformat(timespec="seconds")
            )
        assert 'class="err"' in client.get("/").text
        with db:
            store.set_setting(db, "drafter_seen_at", store.now())
        page = client.get("/").text
        assert "не отвечает" not in page
        assert "черновиков в очереди 1, готово 0" in page
        with db:
            store.set_setting(db, "drafter_seen_at", "2020-01-01T00:00:00+00:00")
            db.execute("DELETE FROM drafts")
        assert "не отвечает" not in client.get("/").text
