import sqlite3
import threading
from collections.abc import Iterator
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

import seed
import store
import web
from helpers import RULES, SEARCH_URL, SEED, Client


@pytest.fixture
def db(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    conn = store.connect(str(tmp_path / "t.db"))
    yield conn
    conn.close()


@pytest.fixture
def server(db: sqlite3.Connection) -> Iterator[ThreadingHTTPServer]:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), web.make_handler(db))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv
    srv.shutdown()
    srv.server_close()


@pytest.fixture
def client(server: ThreadingHTTPServer) -> Client:
    return Client(server.server_address[1])


@pytest.fixture
def seeded(db: sqlite3.Connection) -> None:
    """База с начальными данными: отклики, факты, критерии и URL поиска."""
    seed.import_seed(db, {**SEED, "criteria_rules": RULES, "search_urls": [SEARCH_URL]})
