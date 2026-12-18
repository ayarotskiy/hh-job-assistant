"""Схема SQLite: таблицы, индексы и столбцы, которые на старой базе доводит store.migrate()."""

from __future__ import annotations

BASE_SCHEMA = """
CREATE TABLE IF NOT EXISTS vacancies (
  id INTEGER PRIMARY KEY,
  hh_id TEXT UNIQUE,
  company TEXT NOT NULL,
  title TEXT NOT NULL,
  salary TEXT NOT NULL DEFAULT '',
  accredited INTEGER,            -- 1 есть, 0 нет отметки, NULL не проверяли
  source TEXT NOT NULL DEFAULT 'manual',
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS applications (
  id INTEGER PRIMARY KEY,
  vacancy_id INTEGER NOT NULL UNIQUE REFERENCES vacancies(id),
  status TEXT NOT NULL,
  applied_at TEXT,
  letter TEXT NOT NULL DEFAULT '',
  answers TEXT NOT NULL DEFAULT '[]',   -- [[вопрос, ответ], ...]
  next_step TEXT NOT NULL DEFAULT '',
  notes TEXT NOT NULL DEFAULT '',
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY,
  application_id INTEGER NOT NULL REFERENCES applications(id),
  at TEXT NOT NULL,
  kind TEXT NOT NULL,               -- status | note | import
  text TEXT NOT NULL,
  source TEXT NOT NULL DEFAULT 'manual'
);
CREATE INDEX IF NOT EXISTS events_at ON events(at);
CREATE TABLE IF NOT EXISTS facts (
  id INTEGER PRIMARY KEY,
  topic TEXT NOT NULL,
  text TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS snapshots (
  id INTEGER PRIMARY KEY,
  at TEXT NOT NULL,
  kind TEXT NOT NULL,               -- search | vacancy
  url TEXT NOT NULL DEFAULT '',
  final_url TEXT NOT NULL DEFAULT '',
  http_status INTEGER,
  result TEXT NOT NULL,             -- ok | captcha | login | parse_error | http_error
  error TEXT NOT NULL DEFAULT '',
  file TEXT NOT NULL DEFAULT '',
  items INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS snapshots_at ON snapshots(at);
"""

DRAFTS_SCHEMA = """
CREATE TABLE IF NOT EXISTS drafts (
  id INTEGER PRIMARY KEY,
  application_id INTEGER NOT NULL REFERENCES applications(id),
  state TEXT NOT NULL,              -- queued | running | ready | needs_input | failed
  requested_at TEXT NOT NULL,
  started_at TEXT,
  finished_at TEXT,
  attempts INTEGER NOT NULL DEFAULT 0,
  letter TEXT NOT NULL DEFAULT '',
  gaps TEXT NOT NULL DEFAULT '[]',
  questions TEXT NOT NULL DEFAULT '[]',   -- [[вопрос, ответ или ''], ...]
  fit TEXT NOT NULL DEFAULT '',
  error TEXT NOT NULL DEFAULT '',
  raw TEXT NOT NULL DEFAULT '',
  model TEXT NOT NULL DEFAULT '',
  cost_usd REAL
);
CREATE INDEX IF NOT EXISTS drafts_app ON drafts(application_id);
CREATE INDEX IF NOT EXISTS drafts_state ON drafts(state);
"""

SCHEMA = BASE_SCHEMA + DRAFTS_SCHEMA

# Столбцы, добавленные после этапа 1: на старой базе их доводит migrate().
VACANCY_COLUMNS = [
    ("url", "TEXT NOT NULL DEFAULT ''"),
    ("format", "TEXT NOT NULL DEFAULT ''"),  # remote,hybrid,office через запятую; '' — неизвестно
    ("city", "TEXT NOT NULL DEFAULT ''"),
    ("text", "TEXT NOT NULL DEFAULT ''"),
    ("data", "TEXT NOT NULL DEFAULT '{}'"),  # salary_from/to, currency, gross, experience, applied
    ("verdict", "TEXT"),  # yes | maybe | no | NULL
    ("reasons", "TEXT NOT NULL DEFAULT '[]'"),  # [["+"|"-"|"?", "текст"], ...]
    ("seen_at", "TEXT"),
    ("last_seen_at", "TEXT"),
    ("checked_at", "TEXT"),  # когда разобрана страница вакансии
]
