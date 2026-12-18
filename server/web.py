"""HTTP: маршрутизация к страницам, формам и API. Аутентификацию держит reverse proxy с forward-auth (заголовок Remote-User)."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import sys
import urllib.parse
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from email.message import Message
from http.server import BaseHTTPRequestHandler
from typing import Any, ClassVar

import actions
import drafts
import snapshots
import views
from layout import page
from store import LOCK, get_setting, now, set_setting

HERE = os.path.dirname(os.path.abspath(__file__))
HTML = "text/html; charset=utf-8"
TEXT = "text/plain; charset=utf-8"
JSON = "application/json; charset=utf-8"
STATIC = {"/static/app.css": "text/css; charset=utf-8", "/static/app.js": "text/javascript; charset=utf-8"}
API_MAX_BODY = 5_000_000
FORM_MAX_BODY = 200_000


@dataclass(frozen=True)
class Response:
    code: int
    body: bytes = b""
    ctype: str = HTML
    location: str | None = None  # задан — ответ 303 только с Location и Content-Length: 0


def html_response(code: int, body: str) -> Response:
    return Response(code, body.encode())


def text_response(code: int, body: str) -> Response:
    return Response(code, body.encode(), TEXT)


def json_response(code: int, obj: Mapping[str, object]) -> Response:
    return Response(code, json.dumps(obj, ensure_ascii=False).encode(), JSON)


def redirect(to: str) -> Response:
    return Response(303, location=to)


def not_found(groups: list[str], what: str = "нет такой страницы") -> Response:
    return html_response(404, page("Нет", f"<p>{what}</p>", groups))


@dataclass(frozen=True)
class Request:
    db: sqlite3.Connection
    path: str
    groups: list[str]
    headers: Message
    query: dict[str, list[str]] = field(default_factory=dict)
    form: dict[str, str] = field(default_factory=dict)


type RouteFn = Callable[[Request, re.Match[str]], Response]
type ApiFn = Callable[[sqlite3.Connection, dict[str, Any], re.Match[str]], Response]


def find_route[F](routes: list[tuple[re.Pattern[str], F]], path: str) -> tuple[F, re.Match[str]] | None:
    for pattern, fn in routes:
        m = pattern.fullmatch(path)
        if m:
            return fn, m
    return None


def drafter_denied(req: Request) -> Response | None:
    """Токен исполнителя черновиков: прокси пускает любой токен сервиса, имя берём из Remote-User."""
    if req.headers.get("Remote-User") != get_setting(req.db, "drafter_user", "js-draft"):
        return json_response(403, {"ok": False, "error": "только токен исполнителя"})
    with LOCK, req.db:
        set_setting(req.db, "drafter_seen_at", now())
    return None


# ---------- GET ----------


def get_home(req: Request, m: re.Match[str]) -> Response:
    return html_response(200, views.view_home(req.db, req.groups))


def get_funnel(req: Request, m: re.Match[str]) -> Response:
    return html_response(200, views.view_funnel(req.db, req.groups))


def get_api_next(req: Request, m: re.Match[str]) -> Response:
    return json_response(200, snapshots.api_next(req.db, manual=req.query.get("manual") == ["1"]))


def get_drafts_api(req: Request, m: re.Match[str]) -> Response:
    denied = drafter_denied(req)
    if denied:
        return denied
    if req.path == "/api/drafts/status":
        return json_response(200, {"ok": True, **drafts.counts(req.db)})
    if req.path == "/api/drafts/next":
        return json_response(200, {"draft": drafts.take_next(req.db)})
    return json_response(404, {"ok": False, "error": "нет такого метода"})


def get_snapshots(req: Request, m: re.Match[str]) -> Response:
    return html_response(200, views.view_snapshots(req.db, req.groups))


def get_snapshot_raw(req: Request, m: re.Match[str]) -> Response:
    raw = snapshots.snapshot_html(req.db, int(m.group(1)))
    if raw is None:
        return not_found(req.groups, "нет такого снимка")
    return Response(200, raw, TEXT)


def get_static(req: Request, m: re.Match[str]) -> Response:
    with open(os.path.join(HERE, "static", req.path.rsplit("/", 1)[1]), "rb") as fh:
        return Response(200, fh.read(), STATIC[req.path])


def get_application(req: Request, m: re.Match[str]) -> Response:
    out = views.view_app(req.db, int(m.group(1)), req.groups)
    if not out:
        return not_found(req.groups, "нет такого отклика")
    return html_response(200, out)


def get_new(req: Request, m: re.Match[str]) -> Response:
    return html_response(200, views.view_new(req.groups))


def get_facts(req: Request, m: re.Match[str]) -> Response:
    return html_response(200, views.view_facts(req.db, req.groups))


def get_criteria(req: Request, m: re.Match[str]) -> Response:
    return html_response(200, views.view_criteria(req.db, req.groups))


GET_ROUTES: list[tuple[re.Pattern[str], RouteFn]] = [
    (re.compile(r"/"), get_home),
    (re.compile(r"/funnel"), get_funnel),
    (re.compile(r"/api/next"), get_api_next),
    (re.compile(r"/api/drafts/.*", re.S), get_drafts_api),
    (re.compile(r"/snapshots"), get_snapshots),
    (re.compile(r"/snapshots/(\d+)"), get_snapshot_raw),
    (re.compile("|".join(re.escape(p) for p in STATIC)), get_static),
    (re.compile(r"/a/(\d+)"), get_application),
    (re.compile(r"/new"), get_new),
    (re.compile(r"/facts"), get_facts),
    (re.compile(r"/criteria"), get_criteria),
]


# ---------- POST: формы ----------

APP_ACTIONS: dict[str, Callable[[sqlite3.Connection, int, actions.Form], bool]] = {
    "status": actions.do_status,
    "edit": actions.do_edit,
    "letter": actions.do_letter,
    "answers": actions.do_answers,
    "fact": actions.do_answer_fact,
}


def post_application(req: Request, m: re.Match[str]) -> Response:
    aid = int(m.group(1))
    action = APP_ACTIONS.get(m.group(2))
    ok = actions.do_draft(req.db, aid) if action is None else action(req.db, aid, req.form)
    if ok:
        return redirect(f"/a/{aid}")
    return html_response(400, page("Ошибка", "<p>не получилось</p>", req.groups))


def post_new(req: Request, m: re.Match[str]) -> Response:
    aid, err = actions.do_new(req.db, req.form)
    if aid:
        return redirect(f"/a/{aid}")
    return html_response(400, views.view_new(req.groups, err))


def post_fact(req: Request, m: re.Match[str]) -> Response:
    actions.do_fact(req.db, int(m.group(1)) if m.group(1) else None, req.form)
    return redirect("/facts")


def post_criteria(req: Request, m: re.Match[str]) -> Response:
    err = actions.do_criteria(req.db, req.form)
    if err:
        return html_response(400, views.view_criteria(req.db, req.groups, err))
    return redirect("/criteria")


def post_resume(req: Request, m: re.Match[str]) -> Response:
    snapshots.resume(req.db)
    return redirect("/")


def post_vacancy(req: Request, m: re.Match[str]) -> Response:
    vid, take = int(m.group(1)), m.group(2) == "take"
    aid = actions.do_take(req.db, vid) if take else actions.do_skip(req.db, vid, req.form.get("reason", ""))
    if not aid:
        return not_found(req.groups, "нет такой вакансии")
    return redirect(f"/a/{aid}" if take else "/")


FORM_ROUTES: list[tuple[re.Pattern[str], RouteFn]] = [
    (re.compile(r"/a/(\d+)/(status|edit|draft|letter|answers|fact)"), post_application),
    (re.compile(r"/new"), post_new),
    (re.compile(r"/facts(?:/(\d+))?"), post_fact),
    (re.compile(r"/criteria"), post_criteria),
    (re.compile(r"/hh/resume"), post_resume),
    (re.compile(r"/v/(\d+)/(take|skip)"), post_vacancy),
]


# ---------- POST: API ----------


def post_snapshot(db: sqlite3.Connection, payload: dict[str, Any], m: re.Match[str]) -> Response:
    out = snapshots.api_snapshot(db, payload)
    if out is None:
        return json_response(400, {"ok": False, "error": "нужны kind (search|vacancy), url, html"})
    return json_response(200, out)


def post_block(db: sqlite3.Connection, payload: dict[str, Any], m: re.Match[str]) -> Response:
    return json_response(200, snapshots.api_block(db, payload))


def post_draft_result(db: sqlite3.Connection, payload: dict[str, Any], m: re.Match[str]) -> Response:
    return json_response(*drafts.apply_result(db, int(m.group(1)), payload))


API_ROUTES: list[tuple[re.Pattern[str], ApiFn]] = [
    (re.compile(r"/api/snapshot"), post_snapshot),
    (re.compile(r"/api/block"), post_block),
    (re.compile(r"/api/drafts/(\d+)"), post_draft_result),
]


class JobsHandler(BaseHTTPRequestHandler):
    server_version = "job-search"
    db: ClassVar[sqlite3.Connection]

    def log_message(self, format: str, *args: Any) -> None:  # имя format как в базовом классе: это override
        sys.stderr.write(f"{self.command} {format % args}\n")

    def do_GET(self) -> None:
        url = urllib.parse.urlsplit(self.path)
        req = self._request(url.path, query=urllib.parse.parse_qs(url.query))
        found = find_route(GET_ROUTES, url.path)
        self._send(found[0](req, found[1]) if found else not_found(req.groups))

    def do_POST(self) -> None:
        path = urllib.parse.urlsplit(self.path).path
        self._send(self._api_post(path) if path.startswith("/api/") else self._form_post(path))

    def _api_post(self, path: str) -> Response:
        # Токен API проверяет прокси; куки тут ничего не значат, Origin не смотрим.
        if path.startswith("/api/drafts/"):
            denied = drafter_denied(self._request(path))
            if denied:
                return denied
        n = self._content_length()
        if n > API_MAX_BODY:
            return json_response(413, {"ok": False, "error": "слишком большой запрос"})
        try:
            payload = json.loads(self.rfile.read(n).decode("utf-8", "replace"))
            if not isinstance(payload, dict):
                raise ValueError
        except ValueError:
            return json_response(400, {"ok": False, "error": "нужен JSON-объект"})
        found = find_route(API_ROUTES, path)
        if not found:
            return json_response(404, {"ok": False, "error": "нет такого метода"})
        return found[0](self.db, payload, found[1])

    def _form_post(self, path: str) -> Response:
        # Формы — только со своего адреса: чужая страница не отправит их от имени вошедшего.
        origin = self.headers.get("Origin")
        if origin and urllib.parse.urlsplit(origin).netloc != self.headers.get("Host", ""):
            return text_response(403, "чужой Origin")
        n = self._content_length()
        if n > FORM_MAX_BODY:
            return text_response(413, "слишком большой запрос")
        raw = self.rfile.read(n).decode("utf-8", "replace")
        form = {k: v[-1] for k, v in urllib.parse.parse_qs(raw, keep_blank_values=True).items()}
        req = self._request(path, form=form)
        found = find_route(FORM_ROUTES, path)
        return found[0](req, found[1]) if found else not_found(req.groups)

    def _request(
        self, path: str, query: dict[str, list[str]] | None = None, form: dict[str, str] | None = None
    ) -> Request:
        groups = [g.strip() for g in self.headers.get("Remote-Groups", "").split(",")]
        return Request(self.db, path, groups, self.headers, query or {}, form or {})

    def _content_length(self) -> int:
        return int(self.headers.get("Content-Length") or 0)

    def _send(self, resp: Response) -> None:
        self.send_response(resp.code)
        if resp.location is not None:
            self.send_header("Location", resp.location)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.send_header("Content-Type", resp.ctype)
        self.send_header("Content-Length", str(len(resp.body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(resp.body)


def make_handler(db: sqlite3.Connection) -> type[JobsHandler]:
    class BoundHandler(JobsHandler):
        pass

    BoundHandler.db = db  # не писать `db = db` в теле класса: там это не замыкание
    return BoundHandler
