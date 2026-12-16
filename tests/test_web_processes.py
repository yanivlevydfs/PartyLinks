"""Several web server processes (api.web_processes, cli._serve_processes): each its own core and caches, one
socket, the database pool split between them, one of them saving the cache snapshots (4.12.2026: one process
at 89-94% CPU, searches stuck at "96%")."""

from __future__ import annotations

import os
import re
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from partylinks.api import SITE, _first_web_process, serve_app
from partylinks.config import Settings

# The parent as `serve` runs it, with the scraping worker left out (a test never scrapes).
SERVE = """
import sys
from partylinks import cli
from partylinks.config import get_settings

class NoWorker:
    def __init__(self, *a, **k): pass
    def start(self): pass
    def stop(self): pass

cli.WorkerProcess = NoWorker
settings = get_settings()
sys.exit(cli._serve_processes(settings, {"limit_concurrency": 1000, "timeout_keep_alive": 5}))
"""


def test_only_the_first_process_saves_the_snapshots(tmp_path: Path) -> None:
    settings = Settings(api={"cache_snapshot_dir": str(tmp_path)})
    first = _first_web_process(settings)
    assert first is not None and _first_web_process(settings) is None  # the second one: not first
    first.close()  # the first one gone (a crash): the next one to start takes its place
    again = _first_web_process(settings)
    assert again is not None
    again.close()


def test_each_process_gets_its_share_of_the_database_pool(monkeypatch: object) -> None:
    import pytest

    assert isinstance(monkeypatch, pytest.MonkeyPatch)
    monkeypatch.setenv("PARTYLINKS_API__WEB_PROCESSES", "2")
    from partylinks.config import get_settings

    get_settings.cache_clear()
    try:
        settings = serve_app().state.settings
        base = get_settings().database
        assert settings.database.pool_size == -(-base.pool_size // 2)
        assert settings.database.max_overflow == -(-base.max_overflow // 2)
    finally:
        monkeypatch.delenv("PARTYLINKS_API__WEB_PROCESSES")
        get_settings.cache_clear()


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_two_web_processes_serve_one_socket(tmp_path: Path) -> None:
    port = _free_port()
    env = {
        **os.environ,
        "PARTYLINKS_API__WEB_PROCESSES": "2",
        "PARTYLINKS_API__HOST": "127.0.0.1",
        "PARTYLINKS_API__PORT": str(port),
        "PARTYLINKS_API__CACHE_SNAPSHOT_DIR": str(tmp_path / "cache"),
        "PARTYLINKS_API__OLD_ASSETS_DIR": str(tmp_path / "old-assets"),
        "PARTYLINKS_API__WARM_FILTERS_MINUTES": "0",
        "PARTYLINKS_SCHEDULER__ENABLED": "true",
        "PARTYLINKS_SCHEDULER__SEPARATE_PROCESS": "true",
        "PARTYLINKS_LOGGING__FILE": "",
        "PARTYLINKS_MEDIA__DOWNLOAD": "false",
    }
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0  # pyrefly: ignore[missing-attribute]
    log = tmp_path / "serve.log"
    with open(log, "wb") as out:
        parent = subprocess.Popen([sys.executable, "-c", SERVE], env=env, creationflags=flags, stdout=out, stderr=out)
    try:
        deadline, answers = time.monotonic() + 120, []
        while time.monotonic() < deadline and len(answers) < 20:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/site", timeout=10) as r:
                    answers.append(r.status)
            except OSError:
                assert parent.poll() is None, "the parent stopped"
                time.sleep(0.5)
        assert answers == [200] * 20
        started = set(re.findall(r"Started server process \[(\d+)\]", log.read_text("utf-8", "replace")))
        assert len(started) == 2, log.read_text("utf-8", "replace")[-3000:]  # two web processes, each its own pid
        built = {f.name for f in (SITE / "assets").glob("*")}  # both copied them at once; none when the site is not built
        assert {f.name for f in (tmp_path / "old-assets").glob("*")} == built
        assert (tmp_path / "cache" / "web-first.lock").exists()
    finally:  # a stop signal, as a deploy sends: the parent stops its web processes itself
        parent.send_signal(signal.CTRL_BREAK_EVENT if os.name == "nt" else signal.SIGTERM)  # pyrefly: ignore[missing-attribute]
        try:
            parent.wait(60)
        except subprocess.TimeoutExpired:
            parent.kill()
    assert parent.returncode is not None
