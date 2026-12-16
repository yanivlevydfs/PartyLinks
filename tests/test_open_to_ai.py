"""Every search engine and AI may read the site (the owner, 15.12.2026). ClaudeBot got only 429s (500 pages a day per
address, and it reads from one), CCBot, Bytespider and PetalBot a 403, GPTBot a quick 503 for 15% of its pages."""

from __future__ import annotations

import threading
import time
import urllib.robotparser
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from partylinks.api import BuildGate, CacheBusy, create_app
from partylinks.config import get_settings
from tests.test_storage_api import settings_for

CLAUDE = {"user-agent": "Mozilla/5.0 (compatible; ClaudeBot/1.0; +claudebot@anthropic.com)"}
WELCOME = [
    "Googlebot", "Google-Extended", "Bingbot", "Applebot", "Applebot-Extended", "DuckDuckBot", "YandexBot", "Baiduspider",
    "GPTBot", "OAI-SearchBot", "ChatGPT-User", "ClaudeBot", "Claude-SearchBot", "Claude-User", "PerplexityBot",
    "Perplexity-User", "Amazonbot", "meta-externalagent", "CCBot", "Bytespider", "PetalBot", "MistralAI-User", "Timpibot",
    "meta-webindexer", "Amzn-SearchBot", "Amzn-User", "MistralAI-Index", "Google-Agent", "Google-CloudVertexBot", "OAI-AdsBot",
]  # fmt: skip


def test_an_ai_crawler_reads_past_a_persons_page_limit_and_has_its_own(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    settings.security.page_rate_limit_per_minute = settings.security.page_rate_limit_per_day = 2
    settings.security.welcome_page_rate_limit_per_minute = 5
    app = create_app(settings, start_scheduler=False)
    with TestClient(app, client=("198.51.100.20", 1)) as bot, TestClient(app, client=("198.51.100.21", 1)) as other:
        assert [bot.get("/about", headers=CLAUDE).status_code for _ in range(6)] == [200] * 5 + [429]
        assert [other.get("/about").status_code for _ in range(3)] == [200, 200, 429]


@pytest.mark.parametrize("bot", WELCOME)
def test_the_sites_own_settings_refuse_no_search_engine_or_ai(bot: str) -> None:
    from partylinks.seo import robots

    cfg = get_settings()
    assert not any(b.lower() in bot.lower() for b in [*cfg.security.blocked_bots, *cfg.security.blocked_clients])
    rules = urllib.robotparser.RobotFileParser()
    rules.parse(robots(cfg).splitlines())
    for path in ("/", "/city/tel-aviv", "/e/abc", "/sitemap.xml", "/llms.txt"):
        assert rules.can_fetch(bot, cfg.site.base_url + path), path


def test_an_ai_crawler_waits_for_the_slot_a_few_at_a_time_and_other_bots_do_not() -> None:
    gate = BuildGate(ai_waiting=1)
    assert gate.crawlers.acquire(blocking=False)  # another bot is building
    threading.Timer(0.5, gate.crawlers.release).start()
    started = time.monotonic()
    with pytest.raises(CacheBusy), gate.crawler(8):
        pass
    assert time.monotonic() - started < 0.3
    with gate.crawler(8, ai_wait=3):
        assert time.monotonic() - started >= 0.4
        assert gate.patient.acquire(blocking=False)  # its waiting place is free again while it builds
        with pytest.raises(CacheBusy), gate.crawler(8, ai_wait=3):  # no place to wait in: the quick 503
            pass


def test_any_other_bot_waits_a_moment_in_places_of_its_own() -> None:
    """Yandex and Reflection got a 503 within 15 ms whenever one page was building (16.12.2026)."""
    gate = BuildGate(ai_waiting=1, bot_wait=2, bots_waiting=1)
    assert gate.crawlers.acquire(blocking=False)  # another bot is building
    assert gate.hurried.acquire(blocking=False)  # and one waits: no place left
    started = time.monotonic()
    with pytest.raises(CacheBusy), gate.crawler(8):
        pass
    assert time.monotonic() - started < 0.3
    gate.hurried.release()
    threading.Timer(0.3, gate.crawlers.release).start()
    with gate.crawler(8):
        assert gate.patient.acquire(blocking=False)  # an AI crawler's place was never taken
        assert gate.hurried.acquire(blocking=False)  # its own is free again while it builds


def test_crawlers_read_our_pages_not_the_ticket_sellers() -> None:
    """The owner, 16.12.2026. 449 of Googlebot's 1,183 visits went to /go/, the redirect to the sellers."""
    from urllib.robotparser import RobotFileParser

    from partylinks.config import Settings
    from partylinks.seo import AI_CRAWLERS, robots

    rules = RobotFileParser()
    # Python's parser takes the first rule that matches, Google the longest: without "Allow: /" both read the same.
    rules.parse(robots(Settings()).replace("Allow: /\n", "").splitlines())
    for bot in [*AI_CRAWLERS, "Googlebot", "Applebot", "DuckDuckBot"]:
        assert not rules.can_fetch(bot, "/go/abc") and not rules.can_fetch(bot, "/admin"), bot
        assert all(rules.can_fetch(bot, p) for p in ("/", "/e/abc", "/city/tel-aviv", "/genre/techno", "/sitemap.xml", "/llms-full.txt")), bot
