import json
import os
import sqlite3
import stat
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import pytest

import drafts
import store

ROOT = Path(__file__).resolve().parent.parent
DRAFTER = str(ROOT / "drafter" / "drafter.py")
TOKEN = "sekret-token-4711"
PROMPT_MARK = "УНИКАЛЬНАЯ-МЕТКА-ВАКАНСИИ"

FAKE = """#!/usr/bin/env python3
import json, os, sys, time
prompt = sys.stdin.read()
open(os.environ["FAKE_DUMP"], "w").write(json.dumps({"argv": sys.argv[1:], "prompt": prompt, "cwd": os.getcwd()}))
mode = os.environ.get("FAKE_MODE", "ok")
if sys.argv[1:] == ["--version"]:
    print("9.9.9 (Fake)")
elif mode == "fail":
    sys.stderr.write("boom")
    sys.exit(3)
elif mode == "hang":
    time.sleep(30)
elif mode == "is_error":
    print(json.dumps({"is_error": True, "result": "лимит исчерпан", "total_cost_usd": 0}))
else:
    print(json.dumps({"is_error": False, "total_cost_usd": 0.25,
                      "result": json.dumps({"letter": "Письмо от подставного claude", "gaps": [], "questions": [],
                                            "fit": "ok"}, ensure_ascii=False)}))
"""


@dataclass
class Rig:
    db: sqlite3.Connection
    port: int
    claude: Path
    dump: Path
    envfile: Path
    aid: int
    did: int

    def write_env(self, timeout=10, mode=0o600):
        self.envfile.write_text(
            f"JOBS_URL=http://127.0.0.1:{self.port}\nJOBS_TOKEN_NAME=js-draft\n"
            f"JOBS_TOKEN={TOKEN}\nDRAFT_MODEL=opus\nCLAUDE_BIN={self.claude}\nDRAFT_TIMEOUT={timeout}\n"
        )
        os.chmod(self.envfile, mode)

    def run(self, *args, mode="ok"):
        env = {**os.environ, "FAKE_DUMP": str(self.dump), "FAKE_MODE": mode}
        return subprocess.run(
            [sys.executable, DRAFTER, "--env", str(self.envfile), *args],
            capture_output=True,
            text=True,
            env=env,
            timeout=60,
        )

    def state(self):
        return self.db.execute("SELECT * FROM drafts WHERE id = ?", (self.did,)).fetchone()


@pytest.fixture
def rig(db, server, tmp_path):
    claude = tmp_path / "claude"
    claude.write_text(FAKE)
    claude.chmod(0o755)
    with db:
        vid = db.execute(
            "INSERT INTO vacancies(hh_id, company, title, created_at, text) VALUES ('800001', 'Фирма', 'Dev', ?, ?)",
            (store.now(), PROMPT_MARK),
        ).lastrowid
        aid = db.execute(
            "INSERT INTO applications(vacancy_id, status, updated_at) VALUES (?, 'draft', ?)", (vid, store.now())
        ).lastrowid
    with store.LOCK, db:
        did = drafts.enqueue(db, aid)
    r = Rig(db, server.server_address[1], claude, tmp_path / "dump.json", tmp_path / "drafter.env", aid, did)
    r.write_env()
    return r


def test_ok_prompt_via_stdin_and_no_token_leak(rig, db):
    p = rig.run("--dev-user", "js-draft")
    assert p.returncode == 0, p.stderr
    d = rig.state()
    assert (d["state"], d["cost_usd"], d["model"]) == ("ready", 0.25, "opus")
    assert (
        db.execute("SELECT letter FROM applications WHERE id = ?", (rig.aid,)).fetchone()[0]
        == "Письмо от подставного claude"
    )
    with open(rig.dump) as fh:
        got = json.load(fh)
    assert PROMPT_MARK in got["prompt"]
    for flag in ("-p", "--tools", "--strict-mcp-config", "--no-session-persistence", "--output-format", "json"):
        assert flag in got["argv"]
    assert got["argv"][got["argv"].index("--model") + 1] == "opus"
    assert PROMPT_MARK not in " ".join(got["argv"])
    assert os.path.realpath(got["cwd"]) != os.path.realpath(ROOT)
    for out in (p.stdout, p.stderr):
        assert TOKEN not in out
        assert PROMPT_MARK not in out
        assert "Письмо от подставного" not in out
    assert f"черновик {rig.did}: ok" in p.stdout


def test_claude_failure_posts_failed(rig, db):
    p = rig.run("--dev-user", "js-draft", mode="fail")
    assert p.returncode == 0, p.stderr
    d = rig.state()
    assert d["state"] == "failed"
    assert "код 3" in d["error"]
    assert TOKEN not in p.stdout + p.stderr


def test_is_error_posts_failed(rig, db):
    rig.run("--dev-user", "js-draft", mode="is_error")
    d = rig.state()
    assert d["state"] == "failed"
    assert "лимит исчерпан" in d["error"]


def test_timeout_posts_failed(rig, db):
    rig.write_env(timeout=1)
    t0 = time.monotonic()
    rig.run("--dev-user", "js-draft", mode="hang")
    assert time.monotonic() - t0 < 20
    d = rig.state()
    assert d["state"] == "failed"
    assert "не уложился" in d["error"]


def test_wrong_user_is_fatal_with_hint(rig, db):
    p = rig.run("--dev-user", "js-ext")
    assert p.returncode == 1
    assert "токен не js-draft или не принят" in p.stderr
    assert TOKEN not in p.stdout + p.stderr
    assert rig.state()["state"] == "queued"


def test_wide_permissions_refused(rig, db):
    rig.write_env(mode=0o644)
    p = rig.run("--dev-user", "js-draft")
    assert p.returncode == 1
    assert "шире 600" in p.stderr
    assert rig.state()["state"] == "queued"
    assert stat.S_IMODE(os.stat(rig.envfile).st_mode) == 0o644


def test_max_five_per_run(rig, db):
    with db:
        for i in range(7):
            vid = db.execute(
                "INSERT INTO vacancies(hh_id, company, title, created_at) VALUES (?, 'Ф', 'D', ?)",
                (f"81000{i}", store.now()),
            ).lastrowid
            a = db.execute(
                "INSERT INTO applications(vacancy_id, status, updated_at) VALUES (?, 'draft', ?)", (vid, store.now())
            ).lastrowid
            drafts.enqueue(db, a)
    rig.run("--dev-user", "js-draft")
    n = db.execute("SELECT count(*) FROM drafts WHERE state = 'queued'").fetchone()[0]
    assert n == 3


def test_check(rig, db):
    p = rig.run("--check", "--dev-user", "js-draft")
    assert p.returncode == 0, p.stderr
    assert "queued 1" in p.stdout
    assert "9.9.9" in p.stdout
    assert TOKEN not in p.stdout + p.stderr
    assert rig.state()["state"] == "queued"
