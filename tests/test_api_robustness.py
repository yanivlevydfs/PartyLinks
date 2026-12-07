"""Every GET route, asked with hostile or nonsense input, answers 4xx or 2xx, never 500, and quickly.

The routes are enumerated from the app, so a route added later is fuzzed without touching this file.
The SEO pages are then rendered over a realistic mix of events and their HTML / XML / JSON-LD parsed.
"""

from __future__ import annotations

import json
import re
import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import quote
from xml.etree import ElementTree

from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from pydantic import SecretStr

from partylinks.api import create_app
from partylinks.config import Settings
from partylinks.models import TicketTier
from tests.test_storage_api import event, seed, settings_for

SLOW_S = 5.0  # a request on a handful of events taking longer is a hang, not work
GARBAGE = ["", "-1", "0", "99999999999999999999", "1e308", "nan", "x" * 5000, "שלום עולם", "🎉🔥",
           "' OR 1=1--", "<script>alert(1)</script>", "\x00", "%00", "../../etc/passwd", "2026-13-45"]  # fmt: skip
BAD_PATH = ["x" * 3000, "..", "%00", "%2e%2e%2f", "🎉", "שלום", "' OR '1'='1", "%25", "_", "nope:nope"]
ADMIN = {"authorization": "Bearer s3cret"}
SKIP = {"/go/{event_id:path}"}  # a redirect counted per click (test_security covers it); never a 500 below either


def _settings(tmp_path: Path) -> Settings:
    settings = settings_for(tmp_path)
    settings.admin.token = SecretStr("s3cret")
    settings.security.rate_limit_per_minute = settings.security.data_rate_limit_per_minute = 1_000_000
    settings.security.page_rate_limit_per_minute = settings.security.page_rate_limit_per_day = 1_000_000  # partylinks.page_guard
    settings.security.admin_rate_limit_per_minute = settings.security.ban_after_strikes = 1_000_000
    settings.security.go_rate_limit_per_minute = 1_000_000
    return settings


def _mixed_events() -> list[Any]:
    now = datetime.now(UTC)
    return [
        event("plain", now + timedelta(days=1), venue_name="Gagarin", lineup=["DJ Shadow", "Nina Kraviz"], genres=["techno"]),
        event("free", now + timedelta(hours=3), tickets=[TicketTier(name="Free", price=Decimal(0))], venue_name="Barby"),
        event("no-price", now + timedelta(days=2), tickets=[], images=[], description=None),
        event("no-end", now + timedelta(days=3), end_at=None, latitude=32.08, longitude=34.78),
        event("abroad", now + timedelta(days=10), address="Berlin, Germany", city="Berlin", country="DE",
              latitude=52.52, longitude=13.40, lineup=["Ben Klock"]),
        event("weird", now + timedelta(days=4), title='<b>"Quotes" & </script> שלום 🎉', venue_name="100% _club_",
              description="</script><script>alert(1)</script>"),
        event("past", now - timedelta(days=3), end_at=now - timedelta(days=3) + timedelta(hours=4)),
    ]


def _get_routes(app: Any) -> list[APIRoute]:
    routes = [r for top in app.routes for r in getattr(getattr(top, "original_router", None), "routes", [top])]
    return [r for r in routes if isinstance(r, APIRoute) and "GET" in (r.methods or ()) and r.path not in SKIP]


def _fill(path: str, value: str) -> str:
    return re.sub(r"\{[^}]+\}", quote(value, safe="%") if "%" in value else quote(value, safe=""), path)


def _check(c: TestClient, url: str, failures: list[str], **kw: Any) -> None:
    started = time.perf_counter()
    got = c.get(url, headers=ADMIN, follow_redirects=False, **kw)
    took = time.perf_counter() - started
    if got.status_code >= 500 or took > SLOW_S:
        failures.append(f"{url} {kw.get('params', '')!r:.80} -> {got.status_code} in {took:.1f}s")


def test_every_get_route_survives_hostile_input(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    seed(settings, _mixed_events())
    app = create_app(settings, start_scheduler=False)
    failures: list[str] = []
    with TestClient(app, raise_server_exceptions=False, client=("198.51.100.77", 1)) as c:
        routes = _get_routes(app)
        assert len(routes) > 40  # the enumeration really found the routes
        for route in routes:
            has_path = "{" in route.path
            for value in BAD_PATH if has_path else ["x"]:
                url = _fill(route.path, value)
                _check(c, url, failures)
                for param in route.dependant.query_params:
                    for junk in GARBAGE:
                        _check(c, url, failures, params={param.name: junk})
                    _check(c, url, failures, params={param.name: ["a"] * 300})  # a list param repeated
                if not has_path:
                    break
            if has_path:  # the path params themselves with garbage
                for junk in GARBAGE:
                    _check(c, _fill(route.path, junk), failures)
    assert not failures, "\n".join(failures)


LD = re.compile(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', re.DOTALL)


def _valid_page(got: Any) -> list[Any]:
    html = got.text
    assert html.lstrip().lower().startswith("<!doctype html")
    return [json.loads(block) for block in LD.findall(html)]  # every JSON-LD block parses


def test_seo_pages_render_valid_markup(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    seed(settings, _mixed_events())
    app = create_app(settings, start_scheduler=False)
    with TestClient(app, raise_server_exceptions=False, client=("198.51.100.78", 1)) as c:
        found = c.get("/events", params={"size": 50}).json()["items"]
        slugs = {e["id"]: e.get("slug") or e["id"] for e in found}
        assert "test:past" not in slugs  # never a past event
        for ref in slugs.values():
            got = c.get(f"/event/{quote(ref, safe='')}")
            assert got.status_code == 200, ref
            assert any(str(ld.get("@type", "")).endswith("Event") for ld in _valid_page(got)), ref
        assert c.get("/event/test:past").status_code == 410
        assert c.get("/event/never-was").status_code == 410

        for path in ("/", "/?lang=en", "/tonight", "/weekend", "/genre/techno", "/city/tel-aviv", "/venue/Gagarin",
                     "/artist/DJ%20Shadow", "/venues", "/artists", "/map", "/abroad", "/blog", "/privacy", "/terms"):  # fmt: skip
            got = c.get(path)
            assert got.status_code in (200, 410), path
            _valid_page(got)
        # Share links' tracking tags reuse the cached page; only the language makes another.
        pages = len(app.state.html_cache._items)
        for query in ("fbclid=abc", "utm_source=whatsapp&utm_medium=share", "fbclid=xyz&lang=he"):
            assert c.get(f"/tonight?{query}").status_code == 200
        assert len(app.state.html_cache._items) == pages
        assert 'lang="en"' in c.get("/tonight?fbclid=1&lang=en").text
        for path in ("/genre/no-such-genre", "/city/atlantis"):
            assert c.get(path).status_code == 410, path

        # LIKE wildcards in a name are taken literally: "%" is not every venue.
        assert "Techno night plain" not in c.get("/venue/%25").text
        assert "100% _club_" in c.get("/venue/" + quote("100% _club_", safe="")).text

        sitemap = c.get("/sitemap.xml")
        assert sitemap.status_code == 200
        ElementTree.fromstring(sitemap.content)
        for loc in re.findall(r"<loc>([^<]+)</loc>", sitemap.text):
            part = loc.split("/")[-1]
            got = c.get(f"/{part}")
            assert got.status_code == 200, part
            ElementTree.fromstring(got.content)
        assert c.get("/sitemap-999.xml").status_code == 410
        assert isinstance(c.app, FastAPI)
        assert c.app.state.sitemap_cache.gate is c.app.state.build_gate  # the app's one build gate (1.12.2026)
        assert c.get("/robots.txt").status_code == 200 and "Sitemap:" in c.get("/robots.txt").text
        assert c.get("/llms.txt").status_code == 200
        assert c.get("/blog/rss.xml").status_code == 200 and ElementTree.fromstring(c.get("/blog/rss.xml").content) is not None
        posts = c.get("/posts").json()
        for post in (posts if isinstance(posts, list) else posts.get("items", []))[:5]:
            got = c.get(f"/blog/{post['slug']}")
            assert got.status_code == 200
            _valid_page(got)
        assert c.get("/blog/no-such-post").status_code == 410


def test_a_venue_page_is_that_venue_only(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    now = datetime.now(UTC)
    seed(settings, [
        event("hall", now + timedelta(days=1), venue_name="היכל התרבות"),
        event("hall-rishon", now + timedelta(days=1), venue_name="היכל התרבות ראשון לציון"),
        event("berlin", now + timedelta(days=5), venue_name="Berghain", address="Berlin, Germany", city="Berlin",
              country="DE", latitude=52.51, longitude=13.44),
    ])  # fmt: skip
    app = create_app(settings, start_scheduler=False)
    with TestClient(app, raise_server_exceptions=False, client=("198.51.100.79", 1)) as c:
        found = c.get("/events", params={"venue": "היכל התרבות"}).json()["items"]
        assert [e["id"] for e in found] == ["test:hall"]
        assert [e["id"] for e in c.get("/events", params={"venue": "berghain"}).json()["items"]] == ["test:berlin"]
        page = c.get("/venue/" + quote("היכל התרבות", safe="")).text
        assert "Techno night hall<" in page and "Techno night hall-rishon" not in page
        # A venue abroad is in the index and the sitemap, so its page lists its events and is indexed.
        abroad = c.get("/venue/Berghain").text
        assert "Techno night berlin" in abroad and "noindex" not in abroad
        assert "/venue/Berghain" in c.get("/venues").text


def test_a_cold_page_waits_a_bounded_time_for_a_build_slot() -> None:
    """2026-11-12: crawlers on cold pages held the 4 build slots, every waiting request a thread, until uvicorn's
    200 were full and the whole site answered 503. Now the extra request gets a quick CacheBusy (503)."""
    import threading
    import time

    import pytest

    from partylinks.api import CacheBusy, ResponseCache

    cache, release = ResponseCache(build_wait=0.2), threading.Event()

    def slow() -> bytes:
        release.wait(5)
        return b"x"

    busy = [threading.Thread(target=cache.get, args=((f"/p{i}", ""), slow)) for i in range(4)]
    for t in busy:
        t.start()
    time.sleep(0.1)
    started = time.monotonic()
    with pytest.raises(CacheBusy):
        cache.get(("/cold", ""), lambda: b"y")
    assert time.monotonic() - started < 1
    release.set()
    for t in busy:
        t.join()
    assert cache.get(("/cold", ""), lambda: b"y") == (b"y", 200)  # a slot free again: built as usual


def test_a_person_waits_for_a_build_slot_and_gets_an_answer_not_a_503() -> None:
    """Production, 7.12.2026: a search ("Electro-Disco party") answered "couldn't load": the 4 visitors' slots built
    slow searches for longer than build_wait (8 s) and the person got a 503. A person now waits for a slot
    (visitor_wait); a crawler still gets its quick 503."""
    import threading

    import pytest

    from partylinks.api import CRAWLING, CacheBusy, ResponseCache

    cache = ResponseCache(build_wait=0.2, visitor_wait=10, bot_builds=False)
    release = threading.Event()

    def slow() -> bytes:
        release.wait(5)
        return b"x"

    busy = [threading.Thread(target=cache.get, args=((f"/p{i}", ""), slow)) for i in range(4)]
    for t in busy:
        t.start()
    time.sleep(0.1)
    token = CRAWLING.set(True)
    try:
        with pytest.raises(CacheBusy):  # a crawler: no slot, no wait
            cache.get(("/bot", ""), lambda: b"bot")
    finally:
        CRAWLING.reset(token)
    threading.Timer(0.5, release.set).start()  # the slots free after build_wait has long passed
    started = time.monotonic()
    assert cache.get(("/search", "q=electro"), lambda: b"found") == (b"found", 200)
    assert time.monotonic() - started >= 0.3
    for t in busy:
        t.join()


def test_a_bot_gets_the_api_only_from_the_cache() -> None:
    """4.12.2026: OpenAI's, Meta's and Baidu's calls to the JSON API built answers on the site's one core while
    visitors' searches waited at "96%". A crawler that is no search engine gets a cached copy or a quick 503."""
    import pytest

    from partylinks.api import CRAWLING, SEARCH_ENGINE, CacheBusy, ResponseCache

    cache = ResponseCache(build_wait=1, bot_builds=False)
    crawling = CRAWLING.set(True)
    try:
        with pytest.raises(CacheBusy):
            cache.get(("/events", "q=jazz"), lambda: b"built")
        assert cache.peek(("/events", "q=jazz")) is None  # nothing built for it
        search = SEARCH_ENGINE.set(True)  # Google and Bing still build (on their own slot)
        try:
            assert cache.get(("/events", "q=jazz"), lambda: b"built") == (b"built", 200)
        finally:
            SEARCH_ENGINE.reset(search)
        assert cache.get(("/events", "q=jazz"), lambda: b"rebuilt") == (b"built", 200)  # a cached copy: served
    finally:
        CRAWLING.reset(crawling)
    assert cache.get(("/events", "q=rock"), lambda: b"visitor") == (b"visitor", 200)  # a visitor builds




def test_a_search_engine_never_waits_for_a_json_build() -> None:
    """Production, 4.12.2026: every /events answer of 8 s was OAI-SearchBot waiting the whole build_wait for a slot
    while visitors built, then a 503 anyway, a thread held each time. In the JSON API a search engine builds on a
    free slot at once or gets the 503 at once; on a free slot it still builds."""
    import threading
    import time

    import pytest

    from partylinks.api import CRAWLING, SEARCH_ENGINE, BuildGate, CacheBusy, ResponseCache

    gate = BuildGate()
    cache = ResponseCache(build_wait=8, bot_builds=False, gate=gate)
    building, release = threading.Event(), threading.Event()

    def slow() -> bytes:
        building.set()
        release.wait(10)
        return b"visitor"

    visitor = threading.Thread(target=cache.get, args=(("/events", "q=rock"), slow))
    visitor.start()
    assert building.wait(5)
    crawling, search = CRAWLING.set(True), SEARCH_ENGINE.set(True)
    try:
        started = time.monotonic()
        with pytest.raises(CacheBusy):  # a visitor is building: no wait
            cache.get(("/events", "q=jazz"), lambda: b"bot")
        assert time.monotonic() - started < 1
        release.set()
        visitor.join(10)
        assert cache.get(("/events", "q=jazz"), lambda: b"bot") == (b"bot", 200)  # free: it builds
    finally:
        SEARCH_ENGINE.reset(search)
        CRAWLING.reset(crawling)
        release.set()


def test_a_full_cache_drops_the_least_recently_used_not_everything() -> None:
    from partylinks.api import ResponseCache

    cache = ResponseCache(max_bytes=30)
    for k in ("home", "a", "b"):
        cache.get((k, ""), lambda k=k: k.encode() * 10 if k != "home" else b"h" * 10)
    cache.get(("home", ""), lambda: b"rebuilt")  # a hit: home is now the most recently used
    cache.get(("c", ""), lambda: b"c" * 10)  # full: "a" (least recently used) goes, not everything
    assert cache.peek(("home", "")) == (b"h" * 10, 200) and cache.peek(("a", "")) is None
    assert cache.peek(("b", "")) is not None and cache.peek(("c", "")) is not None


def test_busy_serves_an_old_copy_instead_of_a_503() -> None:
    import threading
    import time

    from partylinks.api import ResponseCache

    cache, release = ResponseCache(build_wait=0.2, max_stale=0), threading.Event()
    cache.get(("/page", ""), lambda: b"old")
    busy = [threading.Thread(target=cache.get, args=((f"/p{i}", ""), lambda: release.wait(5) and b"x")) for i in range(4)]
    for t in busy:
        t.start()
    time.sleep(0.1)
    cache._items[("/page", "")] = (0.0, *cache._items[("/page", "")][1:])  # long expired
    assert cache.get(("/page", ""), lambda: b"new") == (b"old", 200)  # busy: the old copy at once
    release.set()
    for t in busy:
        t.join()


def test_a_missing_page_is_served_but_never_cached(tmp_path: Path) -> None:
    """Crawlers walking expired /e/ links and made-up /v/ codes filled the page cache with "gone" pages and pushed
    the busy pages out (1.12.2026)."""
    app = create_app(settings_for(tmp_path), start_scheduler=False)
    with TestClient(app) as c:
        assert isinstance(c.app, FastAPI)
        for path in ("/e/zzzzzzzz", "/v/zzzzzzzz", "/a/zzzzzzzz"):
            first, again = c.get(path), c.get(path)
            assert first.status_code in (404, 410) and again.status_code == first.status_code
            assert "<h1>" in first.text
        cache = c.app.state.html_cache
        assert not any(k[0].startswith(("/e/", "/v/", "/a/")) for k in cache._items)


def test_landing_info_comes_from_the_response_cache(tmp_path: Path) -> None:
    """The web app asks /landing-info on every landing page; it was built afresh each time, outside the cache and
    its build gate (1.12.2026)."""
    app = create_app(settings_for(tmp_path), start_scheduler=False)
    with TestClient(app) as c:
        assert isinstance(c.app, FastAPI)
        first = c.get("/landing-info", params={"path": "/genre/techno"})
        assert first.status_code == 200 and first.headers["content-type"].startswith("application/json")
        assert c.get("/landing-info", params={"path": "/genre/techno"}).json() == first.json()
        assert any(k[0] == "/landing-info" for k in c.app.state.response_cache._items)
