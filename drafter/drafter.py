#!/usr/bin/env python3
"""Исполнитель черновиков job-search: берёт заявки у сервера, зовёт `claude -p`, возвращает результат.

Промпт собирает и ответ разбирает сервер, здесь только транспорт. Только стандартная библиотека.

  drafter.py                 цикл до пустой очереди, не больше 5 заявок за запуск
  drafter.py --check         статус очереди на сервере и версия claude
  drafter.py --dev-user NAME шлёт Remote-User: NAME сам (проверка без прокси)
  drafter.py --env PATH      другой файл настроек (по умолчанию JOBS_DRAFTER_ENV или
                             ~/.config/job-search/drafter.env)

Настройки (drafter.env, права 600): JOBS_URL, JOBS_TOKEN_NAME=js-draft, JOBS_TOKEN,
DRAFT_MODEL=opus, CLAUDE_BIN, DRAFT_TIMEOUT=600. В лог — только номер, время, стоимость и
обрезанная ошибка: ни токена, ни промпта, ни письма.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from typing import Any, NamedTuple, NoReturn

MAX_PER_RUN = 5
DEFAULT_ENV = "~/.config/job-search/drafter.env"
AUTH_HINT = "токен не js-draft или не принят"


class Fatal(Exception):
    pass


def log(msg: str) -> None:
    print(msg, flush=True)


def load_env(path: str) -> dict[str, str]:
    path = os.path.expanduser(path)
    try:
        st = os.stat(path)
    except OSError as ex:
        raise Fatal(f"нет файла настроек {path}: {ex.strerror}") from ex
    if os.name != "nt" and stat.S_IMODE(st.st_mode) & 0o077:
        raise Fatal(f"права {path} шире 600: chmod 600 {path}")
    out: dict[str, str] = {}
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip().strip("\"'")
    if not out.get("JOBS_URL"):
        raise Fatal("в настройках нет JOBS_URL")
    return out


class Api:
    def __init__(self, cfg: dict[str, str], dev_user: str | None = None) -> None:
        self.base = cfg["JOBS_URL"].rstrip("/")
        self.headers: dict[str, str] = {"Content-Type": "application/json"}
        token = cfg.get("JOBS_TOKEN", "")
        if token:
            raw = f"{cfg.get('JOBS_TOKEN_NAME', 'js-draft')}:{token}".encode()
            self.headers["Authorization"] = "Basic " + base64.b64encode(raw).decode()
        if dev_user:
            self.headers["Remote-User"] = dev_user

    def call(self, method: str, path: str, obj: Any = None) -> tuple[int, Any]:
        req = urllib.request.Request(
            self.base + path,
            method=method,
            headers=self.headers,
            data=json.dumps(obj, ensure_ascii=False).encode() if obj is not None else None,
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.status, json.loads(r.read().decode("utf-8", "replace") or "null")
        except urllib.error.HTTPError as ex:
            if ex.code in (401, 403):
                raise Fatal(AUTH_HINT) from ex
            try:
                return ex.code, json.loads(ex.read().decode("utf-8", "replace"))
            except ValueError:
                return ex.code, None
        except (urllib.error.URLError, OSError, ValueError) as ex:
            raise Fatal(f"сервер недоступен: {type(ex).__name__}") from ex


class ClaudeRun(NamedTuple):
    ok: bool
    output: str  # ответ модели или текст ошибки
    model: str
    cost: float | None


def run_claude(cfg: dict[str, str], prompt: str) -> ClaudeRun:
    timeout = int(cfg.get("DRAFT_TIMEOUT") or 600)
    model = cfg.get("DRAFT_MODEL") or "opus"
    cmd = [
        cfg.get("CLAUDE_BIN") or shutil.which("claude") or "claude",
        "-p",
        "--tools",
        "",
        "--strict-mcp-config",
        "--no-session-persistence",
        "--setting-sources",
        "",
        "--output-format",
        "json",
        "--model",
        model,
    ]
    with tempfile.TemporaryDirectory(prefix="js-draft-") as cwd:
        try:
            p = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=timeout, cwd=cwd)
        except subprocess.TimeoutExpired:
            return ClaudeRun(False, f"claude не уложился в {timeout} с", model, None)
        except OSError as ex:
            return ClaudeRun(False, f"claude не запустился: {ex.strerror}", model, None)
    if p.returncode != 0:
        return ClaudeRun(False, f"claude вернул код {p.returncode}: {(p.stderr or '').strip()[:200]}", model, None)
    try:
        res = json.loads(p.stdout)
        if not isinstance(res, dict):
            raise ValueError
    except ValueError:
        return ClaudeRun(False, "claude вернул не JSON", model, None)
    cost = res.get("total_cost_usd")
    if res.get("is_error"):
        return ClaudeRun(False, f"claude сообщил об ошибке: {str(res.get('result') or '')[:200]}", model, cost)
    return ClaudeRun(True, str(res.get("result") or ""), model, cost)


def work(cfg: dict[str, str], api: Api) -> None:
    for _ in range(MAX_PER_RUN):
        _, body = api.call("GET", "/api/drafts/next")
        d = (body or {}).get("draft")
        if not d:
            return
        t0 = time.monotonic()
        ok, out, model, cost = run_claude(cfg, d["prompt"])
        took = time.monotonic() - t0
        payload = {"ok": True, "output": out, "model": model, "cost_usd": cost} if ok else {"ok": False, "error": out}
        code, _ = api.call("POST", f"/api/drafts/{d['id']}", payload)
        what = "ok" if ok else "ошибка: " + out[:200]
        log(
            f"черновик {d['id']}: {what}, {took:.0f} с"
            + (f", ${cost:.3f}" if cost else "")
            + ("" if code == 200 else f", сервер ответил {code}")
        )


def check(cfg: dict[str, str], api: Api) -> None:
    _, st = api.call("GET", "/api/drafts/status")
    log("сервер: " + ", ".join(f"{k} {v}" for k, v in (st or {}).items() if k != "ok"))
    exe = cfg.get("CLAUDE_BIN") or shutil.which("claude") or "claude"
    try:
        p = subprocess.run([exe, "--version"], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as ex:
        raise Fatal(f"claude не запускается ({exe}): {type(ex).__name__}") from ex
    if p.returncode != 0:
        raise Fatal(f"claude --version вернул код {p.returncode}")
    log("claude: " + p.stdout.strip())


class UsageParser(argparse.ArgumentParser):
    """Любая ошибка разбора — справка из docstring на stdout и код 64 (EX_USAGE)."""

    def error(self, message: str) -> NoReturn:
        print(__doc__)
        raise SystemExit(64)


def build_parser() -> argparse.ArgumentParser:
    parser = UsageParser(add_help=False, allow_abbrev=False)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--env", default=os.environ.get("JOBS_DRAFTER_ENV", DEFAULT_ENV))
    parser.add_argument("--dev-user")
    return parser


def main(argv: list[str]) -> int:
    args = build_parser().parse_args(argv[1:])
    try:
        cfg = load_env(args.env)
        api = Api(cfg, args.dev_user)
        (check if args.check else work)(cfg, api)
    except Fatal as ex:
        print(f"ошибка: {ex}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
