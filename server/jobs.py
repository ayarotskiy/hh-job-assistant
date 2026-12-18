#!/usr/bin/env python3
"""job-search — воронка откликов на hh.ru. Стандартная библиотека, серверный HTML, без JS.

  jobs.py serve                 сервер (JOBS_HOST / JOBS_PORT, по умолчанию 127.0.0.1:8793)
  jobs.py import <seed.json>    импорт откликов, фактов и критериев (повторный — без дублей)

Страницы: / (подбор), /funnel (отклики), /a/<id>, /new, /facts, /criteria, /snapshots,
/static/app.css, /static/app.js (только «скопировать письмо»).
API расширения (токен на пути /api/): GET /api/next, POST /api/snapshot, POST /api/block.
API исполнителя черновиков (тот же путь, но только токен исполнителя): GET /api/drafts/next,
GET /api/drafts/status, POST /api/drafts/<id>. Прокси пускает на /api/ любой токен сервиса,
поэтому имя токена из заголовка Remote-User сверяется с настройкой drafter_user (по умолчанию
js-draft); остальным токенам /api/drafts/* отвечает 403.
База — JOBS_DB (/var/lib/job-search/jobs.db). Сервер сам не аутентифицирует: его ставят за reverse proxy
с forward-auth (заголовки Remote-User и Remote-Groups), доступ только admin. PORTAL_URL — ссылка
«← Портал» в шапке, PORTAL_LOGOUT_URL — «Выйти». Личные данные живут только в базе, в репозитории их нет.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from http.server import ThreadingHTTPServer
from typing import NoReturn

import store
from seed import import_seed
from web import make_handler


def serve(db: sqlite3.Connection, host: str, port: int) -> None:
    srv = ThreadingHTTPServer((host, port), make_handler(db))
    print(f"job-search на http://{host}:{port}", file=sys.stderr)
    srv.serve_forever()


class UsageParser(argparse.ArgumentParser):
    """Любая ошибка разбора — справка из docstring на stdout и код 64 (EX_USAGE)."""

    def error(self, message: str) -> NoReturn:
        print(__doc__)
        raise SystemExit(64)


def build_parser() -> argparse.ArgumentParser:
    parser = UsageParser(add_help=False)
    sub = parser.add_subparsers(dest="cmd", parser_class=UsageParser)
    sub.add_parser("serve", add_help=False)
    imp = sub.add_parser("import", add_help=False)
    imp.add_argument("seed")
    return parser


def main(argv: list[str]) -> int:
    args = build_parser().parse_args(argv[1:])
    if args.cmd == "import":
        with open(args.seed, encoding="utf-8") as fh:
            n = import_seed(store.connect(), json.load(fh))
        print(f"добавлено откликов: {n}")
    else:
        serve(store.connect(), os.environ.get("JOBS_HOST", "127.0.0.1"), int(os.environ.get("JOBS_PORT", "8793")))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
