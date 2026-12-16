"""The page caches survive a deploy: saved on shutdown, read back at startup as stale copies."""

from __future__ import annotations

from pathlib import Path

from partylinks.api import ResponseCache


def _filled(*pages: tuple[str, bytes]) -> ResponseCache:
    cache = ResponseCache(ttl=60, max_stale=3600)
    for path, body in pages:
        cache.get((path, ""), lambda body=body: body)
    return cache


def test_saved_pages_are_served_stale_after_a_restart_and_rebuilt_behind(tmp_path: Path) -> None:
    file = tmp_path / "pages.gz"
    assert _filled(("/", b"home"), ("/events", b"list")).save(file, 1 << 20) == 2

    fresh = ResponseCache(ttl=60, max_stale=3600)
    assert fresh.load(file) == 2
    assert fresh.peek(("/", "")) is None  # no builder yet: the route runs, hands one over and gets the copy
    built: list[str] = []

    def rebuild() -> bytes:
        built.append("/")
        return b"home v2"

    assert fresh.get(("/", ""), rebuild) == (b"home", 200)  # at once, not after a build
    fresh._pool.shutdown(wait=True)
    assert built == ["/"] and fresh.peek(("/", "")) == (b"home v2", 200)


def test_only_the_most_recently_used_fit_the_snapshot(tmp_path: Path) -> None:
    file = tmp_path / "pages.gz"
    cache = _filled(("/old", b"a" * 10), ("/new", b"b" * 10))
    assert cache.save(file, 15) == 1
    fresh = ResponseCache()
    fresh.load(file)
    assert list(fresh._items) == [("/new", "")]


def test_a_cut_off_snapshot_keeps_what_came_before(tmp_path: Path) -> None:
    import gzip

    file = tmp_path / "pages.gz"
    _filled(("/a", b"aaaa"), ("/b", b"bbbb")).save(file, 1 << 20)
    whole = gzip.decompress(file.read_bytes())
    file.write_bytes(gzip.compress(whole[:-2]))
    fresh = ResponseCache()
    assert fresh.load(file) == 1


def test_a_page_built_since_startup_wins_over_the_snapshot(tmp_path: Path) -> None:
    file = tmp_path / "pages.gz"
    _filled(("/", b"old")).save(file, 1 << 20)
    fresh = _filled(("/", b"new"))
    assert fresh.load(file) == 0 and fresh.peek(("/", "")) == (b"new", 200)


def test_crawlers_never_take_a_visitors_build_slot() -> None:
    import pytest

    from partylinks.api import CRAWLING, CacheBusy

    cache = ResponseCache(build_wait=0.05)
    cache.gate.crawlers.acquire()  # a crawler burst holds its slot
    token = CRAWLING.set(True)
    try:
        with pytest.raises(CacheBusy):
            cache.get(("/artist/x", ""), lambda: b"x")  # the next crawler page waits on its own slot
    finally:
        CRAWLING.reset(token)
    assert cache.get(("/", ""), lambda: b"home") == (b"home", 200)  # a visitor is built at once


def test_a_crawler_build_never_starts_while_a_visitor_builds_on_any_cache() -> None:
    """28.11.2026: each cache had slots of its own, so a crawler wave ran a dozen builds on the one core beside a
    visitor's search (6 s). The caches share one gate: while a visitor's page builds, a crawler gets a quick
    CacheBusy (an older copy where there is one) and a background refresh waits."""
    import threading
    import time

    import pytest

    from partylinks.api import CRAWLING, BuildGate, CacheBusy

    gate = BuildGate(refresh_wait=5)
    search, pages = ResponseCache(build_wait=1, gate=gate), ResponseCache(build_wait=1, gate=gate)
    building, done = threading.Event(), threading.Event()

    def slow_search() -> bytes:
        building.set()
        done.wait(5)
        return b"results"

    visitor = threading.Thread(target=search.get, args=(("/events", "q=x"), slow_search))
    visitor.start()
    building.wait(5)
    token = CRAWLING.set(True)
    try:
        started = time.monotonic()
        with pytest.raises(CacheBusy):
            pages.get(("/e/abc", ""), lambda: b"page")  # another cache, the same gate
        assert time.monotonic() - started < 0.5  # at once, not after build_wait
    finally:
        CRAWLING.reset(token)
    refreshed: list[float] = []
    refresh = threading.Thread(target=lambda: (pages._build(("/old", ""), lambda: b"o", background=True), refreshed.append(time.monotonic())))
    refresh.start()
    time.sleep(0.2)
    assert not refreshed  # the background refresh waits for the visitor
    finished = time.monotonic()
    done.set()
    visitor.join()
    refresh.join()
    assert refreshed and refreshed[0] >= finished
    token = CRAWLING.set(True)
    try:
        assert pages.get(("/e/abc", ""), lambda: b"page") == (b"page", 200)  # no visitor building: built
    finally:
        CRAWLING.reset(token)


def test_cloud_networks_that_crawl_as_chrome_count_as_crawlers() -> None:
    from partylinks.api import from_crawler_network
    from partylinks.config import ApiSettings

    nets = tuple(ApiSettings().crawler_networks)
    assert from_crawler_network("47.82.55.172", nets) and from_crawler_network("47.79.15.75", nets)  # Alibaba
    assert not from_crawler_network("79.177.10.20", nets)  # an Israeli home line
    assert not from_crawler_network("", nets) and not from_crawler_network("testclient", nets)


def test_link_previews_count_as_visitors() -> None:
    from partylinks.api import is_crawler

    assert is_crawler("Mozilla/5.0 (compatible; YandexBot/3.0; +http://yandex.com/bots)")
    assert is_crawler("Mozilla/5.0 (compatible; meta-externalagent/1.1)")
    assert is_crawler("Lightpanda/1.0")
    assert is_crawler("Mozilla/5.0 Chrome/145.0.0.0 Safari/537.36 (compatible; meta-webindexer/1.1)")
    assert not is_crawler("WhatsApp/2.23.20.0")
    assert not is_crawler("facebookexternalhit/1.1 (+http://www.facebook.com/externalhit_uatext.php)")
    assert not is_crawler("TelegramBot (like TwitterBot)")
    assert not is_crawler("Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X) Safari/604.1")


def test_other_bots_get_a_busy_slot_at_once_search_engines_wait_on_their_own() -> None:
    """29.11.2026: every bot waited the whole build_wait (8 s, a thread held) behind the one crawler slot and then
    got its 503 anyway; Googlebot queued behind Yandex, Amazon and Meta."""
    import time

    import pytest

    from partylinks.api import CRAWLING, SEARCH_ENGINE, CacheBusy

    cache = ResponseCache(build_wait=1)
    cache.gate.crawlers.acquire()  # another bot is building
    token = CRAWLING.set(True)
    try:
        started = time.monotonic()
        with pytest.raises(CacheBusy):
            cache.get(("/abroad/x", ""), lambda: b"x")
        assert time.monotonic() - started < 0.3  # at once, not after build_wait
        search = SEARCH_ENGINE.set(True)
        try:
            assert cache.get(("/city/x", ""), lambda: b"city") == (b"city", 200)  # Google's own slot
            cache.gate.search.acquire()
            started = time.monotonic()
            with pytest.raises(CacheBusy):
                cache.get(("/city/y", ""), lambda: b"y")
            assert time.monotonic() - started >= 0.9  # a search engine waits for its slot
        finally:
            SEARCH_ENGINE.reset(search)
    finally:
        CRAWLING.reset(token)


def test_search_engine_agents() -> None:
    from partylinks.api import _agents
    from partylinks.config import ApiSettings

    api = ApiSettings()
    search, person, ai = (_agents(tuple(a)) for a in (api.search_agents, api.visitor_agents, api.ai_search_agents))
    assert search and person and ai
    assert search.search("Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)")
    assert search.search("Mozilla/5.0 AppleWebKit/537.36 (compatible; bingbot/2.0)")
    # Applebot brings visitors: with the AI search engines, whose JSON waits, not on Google's slot (16.12.2026).
    assert not search.search("Applebot/0.1") and ai.search("Mozilla/5.0 (Macintosh) Safari/605.1.15 (Applebot/0.1; +http://www.apple.com/go/applebot)")
    assert ai.search("Mozilla/5.0 (Macintosh) Chrome/131.0.0.0 Safari/537.36; compatible; OAI-SearchBot/1.4")
    assert not search.search("Mozilla/5.0 (compatible; YandexBot/3.0)")
    assert not search.search("Mozilla/5.0 (compatible; Amazonbot/0.1)")
    assert not search.search("Mozilla/5.0 AppleWebKit/537.36 (compatible; GPTBot/1.4; +https://openai.com/gptbot)")
    # A person asking ChatGPT about the page right now: a visitor, not a bot.
    assert person.search("Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko); compatible; ChatGPT-User/1.0")
    assert person.search("Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko; compatible; Claude-User/1.0)")
    assert ai.search("Mozilla/5.0 (compatible; Claude-SearchBot/1.0; +Claude-SearchBot@anthropic.com)")
    assert ai.search("Mozilla/5.0 (compatible; PerplexityBot/1.0; +https://perplexity.ai/perplexitybot)")
    assert not search.search("Mozilla/5.0 (compatible; ClaudeBot/1.0; +claudebot@anthropic.com)")  # training
    assert _agents(()) is None


def test_two_saves_at_once_both_land(tmp_path: Path) -> None:
    """The shutdown save and a periodic one still in its thread wrote one shared .part: the second rename
    failed with FileNotFoundError (deploy of 2.12.2026). Each writer now has its own .part."""
    import threading

    file = tmp_path / "pages.gz"
    cache = _filled(*((f"/p{i}", b"x" * 20_000) for i in range(50)))
    errors: list[BaseException] = []

    def save() -> None:
        try:
            cache.save(file, 1 << 30)
        except BaseException as exc:  # noqa: BLE001 - collected for the assert
            errors.append(exc)

    threads = [threading.Thread(target=save) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert ResponseCache().load(file) == 50
    assert not list(tmp_path.glob("*.part"))
