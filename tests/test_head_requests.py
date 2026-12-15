"""HEAD on a public page or file answers as GET does, without the body, and never sets off a GET that counts something."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import anyio
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from partylinks.api import create_app
from partylinks.db import ClickRow, EventRow
from tests.test_storage_api import event, seed, settings_for

SITE = Path(__file__).resolve().parents[1] / "web" / "dist" / "index.html"
built = pytest.mark.skipif(not SITE.is_file(), reason="the pages need the web build (web/dist)")
BROWSER = {"user-agent": "Mozilla/5.0 (Windows NT 10.0) Chrome/130", "accept-encoding": "gzip"}


def _app(tmp_path: Path) -> tuple[Any, str]:
    settings = settings_for(tmp_path)
    db = seed(settings, [event("a", datetime.now(UTC) + timedelta(days=2))])
    with db.session() as session:
        code = session.scalar(select(EventRow.code))
    return create_app(settings, start_scheduler=False), str(code)


def _same(client: TestClient, path: str, expected: int) -> None:
    got = client.get(path)  # first, so both answers come from the same cached page
    head = client.head(path)
    assert (got.status_code, head.status_code) == (expected, expected), path
    assert dict(head.headers) == dict(client.get(path).headers), path
    assert head.content == b"", path


def test_head_on_crawl_files_is_get_without_the_body(tmp_path: Path) -> None:
    app, _ = _app(tmp_path)
    with TestClient(app, headers=BROWSER) as client:
        for path in ("/sitemap.xml", "/sitemap-pages-1.xml", "/robots.txt", "/llms.txt", "/health"):
            _same(client, path, 200)
        assert client.head("/sitemap.xml").headers["content-type"] == "application/xml"
        _same(client, "/sitemap-99999.xml", 410)
        _same(client, "/no-such-page", 410)


@built
def test_head_on_pages_is_get_without_the_body(tmp_path: Path) -> None:
    app, code = _app(tmp_path)
    with TestClient(app, headers=BROWSER, follow_redirects=False) as client:
        for path in ("/", "/?lang=en", "/tonight", "/venues", "/about", f"/e/{code}", "/favicon.svg"):
            _same(client, path, 200)
        _same(client, f"/e/{code}/words", 301)
        _same(client, "/e/zzzzzzzz", 410)
        assert client.head("/venues").status_code == 200  # no GET of it needed first


def test_no_body_is_sent_to_a_head(tmp_path: Path) -> None:
    """The test client drops a HEAD's body itself, so the messages are read from the app."""
    app, _ = _app(tmp_path)
    sent: list[dict[str, Any]] = []

    async def call() -> None:
        async def receive() -> dict[str, Any]:
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message: Any) -> None:
            sent.append(message)

        scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "HEAD", "scheme": "http",
                 "path": "/robots.txt", "raw_path": b"/robots.txt", "query_string": b"", "root_path": "",
                 "headers": [(b"host", b"localhost"), (b"user-agent", b"Mozilla/5.0")],
                 "client": ("127.0.0.1", 1), "server": ("localhost", 80)}  # fmt: skip
        await app(scope, receive, send)
        assert scope["method"] == "HEAD"  # the server's own scope (its access log) is left alone

    with TestClient(app):
        anyio.run(call)
    assert sent[0]["status"] == 200 and int(dict(sent[0]["headers"])[b"content-length"]) > 0
    assert not sent[-1].get("more_body") and all(not m["body"] for m in sent[1:])


def test_head_never_runs_a_get_that_does_something(tmp_path: Path) -> None:
    app, code = _app(tmp_path)
    with TestClient(app, headers=BROWSER, follow_redirects=False) as client:
        for path in (f"/go/{code}", "/go/test:a", "/auth/google/login", "/auth/google/callback", "/api/me",
                     "/api/email/unsubscribe", f"/events/{code}", "/events?q=techno&sponsored=true", "/weather?city=x",
                     "/images/1/mail-600x315.jpg", "/sources", "/runs", "/admin/api/overview"):  # fmt: skip
            head = client.head(path)
            assert head.status_code in (405, 410) and "location" not in head.headers, path
        with app.state.db.session(write=False) as session:
            assert session.scalar(select(func.count()).select_from(ClickRow)) == 0
        assert client.get(f"/go/{code}").status_code == 302  # the GET still counts
        with app.state.db.session(write=False) as session:
            assert session.scalar(select(func.count()).select_from(ClickRow)) == 1


def test_other_methods_are_unchanged(tmp_path: Path) -> None:
    app, _ = _app(tmp_path)
    with TestClient(app, headers=BROWSER) as client:
        for method in ("POST", "PUT", "DELETE"):
            assert client.request(method, "/sitemap.xml").status_code == 405


def test_head_counts_toward_the_page_limit(tmp_path: Path) -> None:
    """A HEAD builds the page as a GET does, so it is no way around the share of pages per address."""
    settings = settings_for(tmp_path)
    settings.security.page_rate_limit_per_minute = 2
    seed(settings, [])
    app = create_app(settings, start_scheduler=False)
    if not SITE.is_file():
        pytest.skip("the pages need the web build (web/dist)")
    with TestClient(app, headers=BROWSER, client=("198.51.100.77", 1)) as outsider:
        assert [outsider.head("/about").status_code for _ in range(3)] == [200, 200, 429]
