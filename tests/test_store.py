import sqlite3

import pytest

import seed
import store
from helpers import SEED

pytestmark = pytest.mark.usefixtures("seeded")


def test_import_is_idempotent(db):
    assert seed.import_seed(db, SEED) == 0
    assert db.execute("SELECT count(*) FROM applications").fetchone()[0] == 3
    assert db.execute("SELECT count(*) FROM facts").fetchone()[0] == 1


def test_migrate_old_schema(tmp_path):
    path = str(tmp_path / "old.db")
    old = sqlite3.connect(path)
    old.executescript("""
CREATE TABLE vacancies (id INTEGER PRIMARY KEY, hh_id TEXT UNIQUE, company TEXT NOT NULL, title TEXT NOT NULL,
  salary TEXT NOT NULL DEFAULT '', accredited INTEGER, source TEXT NOT NULL DEFAULT 'manual', created_at TEXT NOT NULL);
INSERT INTO vacancies(hh_id, company, title, created_at) VALUES ('1', 'К', 'В', '2026-11-01');
CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
INSERT INTO settings VALUES ('criteria', 'удалённо');""")
    old.commit()
    old.close()
    db = store.connect(path)
    cols = {r["name"] for r in db.execute("PRAGMA table_info(vacancies)")}
    assert {
        "url",
        "format",
        "city",
        "text",
        "data",
        "verdict",
        "reasons",
        "seen_at",
        "last_seen_at",
        "checked_at",
    } <= cols
    assert db.execute("SELECT title, data FROM vacancies").fetchone()[:] == ("В", "{}")
    assert db.execute("SELECT count(*) FROM snapshots").fetchone()[0] == 0
    store.connect(path).close()  # повторно — без ошибок
    db.close()
