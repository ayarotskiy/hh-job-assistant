"""Общие помощники тестов: фикстуры-файлы hh и HTTP-клиент к тестовому серверу."""

import http.client
import json
import sqlite3
import urllib.parse
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import store

FIXTURES = Path(__file__).parent / "fixtures"
SEED: dict[str, Any] = json.loads((Path(__file__).parent / "data" / "seed.json").read_text(encoding="utf-8"))
SEARCH_URL = "https://hh.ru/search/vacancy?text=test&label=accredited_it&order_by=publication_time"
RULES = {"min_salary": ["300000"], "stop_words": ["Android"], "plus_words": ["LLM"], "stack": ["Symfony"]}
EXT = {"Origin": "chrome-extension://abcdefghijklmnop"}


def fixture_text(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


@dataclass(frozen=True)
class Reply:
    status: int
    text: str
    headers: http.client.HTTPMessage

    @property
    def location(self) -> str | None:
        return self.headers.get("Location")

    def json(self) -> Any:
        return json.loads(self.text)


class Client:
    def __init__(self, port: int) -> None:
        self.port = port

    def request(
        self, method: str, path: str, body: str | None = None, headers: Mapping[str, str] | None = None
    ) -> Reply:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request(method, path, body=body, headers=dict(headers or {}))
            resp = conn.getresponse()
            return Reply(resp.status, resp.read().decode(), resp.msg)
        finally:
            conn.close()

    def get(self, path: str, headers: Mapping[str, str] | None = None) -> Reply:
        return self.request("GET", path, headers=headers)

    def post_json(self, path: str, obj: Any, headers: Mapping[str, str] | None = None) -> Reply:
        return self.request("POST", path, json.dumps(obj), {"Content-Type": "application/json", **(headers or {})})

    def post_form(
        self, path: str, form: Mapping[str, str] | None = None, headers: Mapping[str, str] | None = None
    ) -> Reply:
        body = urllib.parse.urlencode(form) if form is not None else None
        content_type = {"Content-Type": "application/x-www-form-urlencoded"} if body else {}
        return self.request("POST", path, body, {**content_type, **(headers or {})})


def snap(client: Client, kind: str, url: str, html: str, final_url: str | None = None, status: int = 200) -> Reply:
    """Отправляет снимок как расширение Chrome."""
    return client.post_json(
        "/api/snapshot",
        {"kind": kind, "url": url, "final_url": final_url or url, "http_status": status, "html": html},
        EXT,
    )


def pin(db: sqlite3.Connection, at: datetime) -> None:
    """Снимки «сделаны» минуту назад относительно условного времени теста."""
    with db:
        db.execute("UPDATE snapshots SET at = ?", (store.iso(at - timedelta(minutes=1)),))


def vac(db: sqlite3.Connection, hh_id: str) -> sqlite3.Row:
    return db.execute("SELECT * FROM vacancies WHERE hh_id = ?", (hh_id,)).fetchone()


def noon_nsk() -> datetime:
    """Сегодняшний полдень по Новосибирску: внутри окна поиска."""
    d = datetime.now(store.TZ).replace(hour=12, minute=0, second=0, microsecond=0)
    return d.astimezone(UTC)
