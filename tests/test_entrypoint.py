"""jobs.py как настоящий скрипт: так его запускает systemd (python3 server/jobs.py serve)."""

import http.client
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

JOBS = str(Path(__file__).resolve().parent.parent / "server" / "jobs.py")


def run_jobs(*args, db_path):
    env = {**os.environ, "JOBS_DB": str(db_path)}
    return subprocess.run([sys.executable, JOBS, *args], capture_output=True, text=True, env=env, timeout=60)


def test_import_command(tmp_path):
    seed_file = tmp_path / "seed.json"
    seed_file.write_text(
        json.dumps(
            {
                "applications": [
                    {"hh_id": "100", "company": "Альфа", "title": "Lead", "status": "sent", "applied_at": "2026-11-28"}
                ]
            }
        ),
        encoding="utf-8",
    )
    p = run_jobs("import", str(seed_file), db_path=tmp_path / "jobs.db")
    assert p.returncode == 0, p.stderr
    assert "добавлено откликов: 1" in p.stdout


def test_unknown_command_prints_usage(tmp_path):
    p = run_jobs("bogus", db_path=tmp_path / "jobs.db")
    assert p.returncode == 64
    assert "jobs.py serve" in p.stdout


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_serve_starts_as_script_and_answers_api_next(tmp_path):
    port = free_port()
    env = {**os.environ, "JOBS_DB": str(tmp_path / "jobs.db"), "JOBS_HOST": "127.0.0.1", "JOBS_PORT": str(port)}
    proc = subprocess.Popen([sys.executable, JOBS, "serve"], env=env, stderr=subprocess.PIPE, text=True)
    try:
        deadline = time.monotonic() + 30
        status, body = None, ""
        while time.monotonic() < deadline and proc.poll() is None:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
            try:
                conn.request("GET", "/api/next", headers={"Remote-User": "js-ext", "Remote-Groups": "jobs"})
                resp = conn.getresponse()
                status, body = resp.status, resp.read().decode()
                break
            except OSError:
                time.sleep(0.1)
            finally:
                conn.close()
        assert proc.poll() is None, proc.stderr.read() if proc.stderr else ""
        assert status == 200
        assert json.loads(body)["stop"] is False
    finally:
        proc.terminate()
        proc.wait(timeout=10)
        if proc.stderr:
            proc.stderr.close()
    assert proc.returncode is not None
