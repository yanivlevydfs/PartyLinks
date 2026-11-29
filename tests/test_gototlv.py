"""Daniel Tel Aviv (gototlv.co.il): rows of its events.json."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import text

from partylinks.config import HttpSettings, Settings
from partylinks.db import Database, upsert_events
from partylinks.dedup import page_key
from partylinks.enrichment import Enricher
from partylinks.models import ScrapedEvent
from partylinks.scrapers.gototlv import GotoTlvScraper, GotoTlvSettings, artwork, parse_event
from partylinks.service import ScrapeService

TZ = "Asia/Jerusalem"
S = GotoTlvSettings(cron="50 9,21 * * *")

PARTY = {
    "id": "decision-gagarin-1211", "title": "DECISION: אסטרל פרוג׳קשן וטלמסקה", "date": "2026-11-12",
    "endDate": "2026-11-13", "time": "23:00 עד 06:00 למחרת", "location": "גגרין, דרך קיבוץ גלויות 13",
    "category": "מסיבות", "price": 108, "priceText": "החל ב-108 ₪ כולל עמלה",
    "description": "ליין טראנס.", "url": "https://go-out.co/event/1793464308719", "published": True,
    "expiresAt": "2026-11-13T06:00:00+02:00", "overnight": True,
}  # fmt: skip
NO_CLOCK = {
    "id": "art-weekend", "title": "אוהבים אמנות. עושים אמנות.", "date": "2026-11-11", "endDate": "2026-11-14",
    "time": "שעות משתנות לפי מתחם", "location": "גן הכובשים, גלריות וסטודיו ברחבי העיר", "category": "תרבות",
    "price": 0, "priceText": "אירועי הליבה בחינם", "url": "https://www.tel-aviv.gov.il/Pages/MainItemPage.aspx?ItemID=14590",
    "published": True, "expiresAt": "2026-11-14T20:00:00+02:00",
}  # fmt: skip
SOCIAL = {
    "id": "people-like-us-1411", "title": "People Like Us: רוקדים מול הים", "date": "2026-11-14",
    "time": "16:00-20:30", "location": "האוזן; פרטי הכניסה בכרטיס", "category": "מסיבות", "price": None,
    "priceText": "חינם עד חצות בהרשמה; 60 ₪ לכל הלילה", "url": "https://www.instagram.com/peoplelikeustlv/",
    "published": True,
}  # fmt: skip


def _genres(event: ScrapedEvent | None) -> list[str]:
    """The canonical genres the enricher gives a parsed row (one that must parse and be kept)."""
    assert event is not None
    settings = Settings()
    enriched = Enricher(settings.enrichment, settings.timezone).enrich(event)
    assert enriched is not None
    return list(enriched.genres)


def test_party_with_seller_link_and_overnight_end() -> None:
    e = parse_event(PARTY, S, TZ)
    assert e is not None and e.source == "gototlv" and e.source_event_id == "decision-gagarin-1211"
    assert e.start_at is not None and e.time_known
    assert e.start_at.isoformat() == "2026-11-12T23:00:00+02:00"
    end = e.end_at
    assert end is not None
    assert end.isoformat() == "2026-11-13T06:00:00+02:00"
    assert (e.venue_name, e.address, e.city) == ("גגרין", "דרך קיבוץ גלויות 13, תל אביב-יפו", "תל אביב-יפו")
    assert str(e.url) == e.extra["purchase_url"] == "https://go-out.co/event/1793464308719"
    assert e.min_price == Decimal(108) and e.source_genres == ["מסיבות"]
    assert "nightclubs" in _genres(e)


def test_no_clock_is_free_and_cultural() -> None:
    e = parse_event(NO_CLOCK, S, TZ)
    assert e is not None
    assert not e.time_known and e.start_at is not None
    assert e.start_at.isoformat() == "2026-11-11T00:00:00+02:00"
    assert e.tickets[0].is_free and e.min_price == 0
    assert "culture" in _genres(e)


def test_social_link_dropped_and_venue_note_cut() -> None:
    e = parse_event(SOCIAL, S, TZ)
    assert (
        e is not None and e.extra["purchase_url"] is None and str(e.url) == "https://gototlv.co.il/#people-like-us-1411"
    )
    assert e.venue_name == "האוזן" and e.address == "האוזן, תל אביב-יפו"
    assert e.tickets[0].is_free  # "חינם עד חצות" with no number
    assert e.end_at is None


def test_unpublished_skipped_and_logo_not_artwork() -> None:
    assert parse_event({**PARTY, "published": False}, S, TZ) is None
    assert artwork('<meta property="og:image" content="https://x.co/img/site-logo.png">') is None
    assert artwork('<meta property="og:image" content="https://x.co/e/1.jpg">') == "https://x.co/e/1.jpg"


def test_photography_from_title_not_from_small_print() -> None:
    festival = {**NO_CLOCK, "id": "photo-israel", "title": "פסטיבל הצילום הבינלאומי"}
    assert "photography" in _genres(parse_event(festival, S, TZ))
    talk = {**NO_CLOCK, "id": "talk", "title": "ערב שירה", "description": "האירוע יצולם. צילום: דנה לוי"}
    assert "photography" not in _genres(parse_event(talk, S, TZ))


# ------------------------------------------------------------------ artwork of the linked pages
FAST = HttpSettings(request_delay_seconds=0, backoff_seconds=0, max_retries=1, pace={"enabled": False})
PAGE = '<html><head><meta property="og:image" content="https://img.example/{name}.jpg"></head></html>'
Page = Callable[[httpx.Request], Awaitable[httpx.Response]]


def _row(event_id: str, url: str) -> dict[str, Any]:
    day = (datetime.now(UTC) + timedelta(days=3)).date().isoformat()
    return {**PARTY, "id": event_id, "url": url, "date": day, "endDate": None, "expiresAt": None}


def _run(
    rows: list[dict[str, Any]],
    page: Page,
    *,
    http: HttpSettings = FAST,
    settings: GotoTlvSettings = S,
    stored: dict[str, str] | None = None,
) -> tuple[list[ScrapedEvent], GotoTlvScraper]:
    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/events.json":
            return httpx.Response(200, json=rows)
        return await page(request)

    async def linked(links: list[str]) -> dict[str, str]:
        return stored or {}

    async def run() -> tuple[list[ScrapedEvent], GotoTlvScraper]:
        scraper = GotoTlvScraper(settings, http, TZ)
        scraper.linked_artwork = linked
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        scraper._client = client
        try:
            return [e async for e in scraper.scrape()], scraper
        finally:
            await client.aclose()

    return asyncio.run(run())


def test_a_page_waiting_for_its_turn_is_not_timed_out() -> None:
    """27.11.2026: the timeout ran from the start of the run, so 17 of 32 pages still queued behind the
    (slowed) pace all timed out at the same second and the run was partial."""

    async def slow(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0.1)
        return httpx.Response(200, text=PAGE.format(name=request.url.path.strip("/")))

    rows = [_row(f"e{i}", f"https://site{i}.example/p{i}") for i in range(6)]
    settings = GotoTlvSettings(cron="50 9,21 * * *", artwork_timeout_seconds=0.3)
    events, scraper = _run(rows, slow, http=FAST.model_copy(update={"concurrency": 1}), settings=settings)
    assert scraper.failures == []
    assert sorted(e.images[0] for e in events) == [f"https://img.example/p{i}.jpg" for i in range(6)]


def test_a_page_still_throttled_after_the_retries_is_asked_again_after_its_retry_after() -> None:
    """chillz.com answered 429 to the artwork pages (26.11 and 29.11.2026): a skipped artwork, a partial run."""
    calls: list[str] = []

    async def throttled(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if len(calls) <= 2:  # both attempts of the usual retries (max_retries=1)
            return httpx.Response(429, headers={"Retry-After": "0"})
        return httpx.Response(200, text=PAGE.format(name="spin"))

    events, scraper = _run([_row("spin", "https://chillz.com/en/spin-me-round")], throttled)
    assert scraper.failures == [] and len(calls) == 3
    assert events[0].images == ["https://img.example/spin.jpg"]


def test_a_page_throttled_even_then_is_a_failure() -> None:
    async def throttled(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, headers={"Retry-After": "0"})

    events, scraper = _run([_row("spin", "https://chillz.com/en/spin-me-round")], throttled)
    assert events[0].images == [] and len(scraper.failures) == 1 and "429" in scraper.failures[0]


def test_artwork_another_source_stored_for_the_linked_page_is_taken_without_a_request() -> None:
    """The chillz source stores its own events' pictures: the guide's link to them needs no request."""
    asked: list[str] = []

    async def page(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        return httpx.Response(200, text=PAGE.format(name="fetched"))

    stored = {page_key("https://chillz.com/he/spin-me-round"): "https://cdn.chillz.example/spin.jpg"}
    rows = [_row("spin", "https://chillz.com/en/spin-me-round"), _row("other", "https://matmon.space/events/x")]
    events, scraper = _run(rows, page, stored=stored)
    images = {e.source_event_id: e.images for e in events}
    assert images == {"spin": ["https://cdn.chillz.example/spin.jpg"], "other": ["https://img.example/fetched.jpg"]}
    assert asked == ["https://matmon.space/events/x"] and scraper.failures == []


def test_a_linked_site_refusing_our_vpn_gives_no_artwork_and_neither_fails_nor_blocks_the_run() -> None:
    """tel-aviv.gov.il's firewall (472), namalyafo.co.il (403): through the VPN a refusal raises
    SourceBlockedError, which would have ended the whole run as blocked."""

    async def refused(request: httpx.Request) -> httpx.Response:
        status = 472 if request.url.host == "www.tel-aviv.gov.il" else 200
        return httpx.Response(status, text=PAGE.format(name="ok"))

    http = FAST.model_copy(update={"israel_vpn": "http://vpn:8888"})
    settings = GotoTlvSettings(cron="50 9,21 * * *", vpn=True)
    city = "https://www.tel-aviv.gov.il/Pages/MainItemPage.aspx?ItemID=50064"
    events, scraper = _run(
        [_row("city", city), _row("ok", "https://ok.example/e")], refused, http=http, settings=settings
    )
    images = {e.source_event_id: e.images for e in events}
    assert images == {"city": [], "ok": ["https://img.example/ok.jpg"]} and scraper.failures == []


def test_page_key_drops_the_language_prefix() -> None:
    assert page_key("https://chillz.com/en/spin-me-round") == page_key("https://www.chillz.com/he/spin-me-round/")
    assert page_key("https://chillz.com/en/spin-me-round") == "chillz.com/spin-me-round"
    assert page_key("https://go-out.co/event/17") == "go-out.co/event/17"
    assert page_key("https://x.example/energy") == "x.example/energy"  # "en" only as a whole segment


def test_service_finds_the_artwork_other_sources_stored_for_the_linked_pages(tmp_path: Path) -> None:
    settings = Settings(
        scheduler={"enabled": False},
        media={"download": False, "storage": "filesystem", "directory": str(tmp_path / "media")},
    )
    db = Database(settings.database.url)
    db.create_schema()
    start = datetime.now(UTC) + timedelta(days=2)

    def stored(source: str, eid: str, url: str, image: str, **extra: Any) -> ScrapedEvent:
        return ScrapedEvent(
            source=source,
            source_event_id=eid,
            url=url,
            title=f"Party {eid}",
            start_at=start,
            images=[image],
            extra=extra,
        )

    ogo_ticket = "https://go-out.co/event/17"
    with db.session() as session:
        upsert_events(
            session,
            [
                stored("chillz", "spin", "https://chillz.com/he/spin-me-round", "https://cdn.example/spin.jpg"),
                stored("ogo", "o1", "https://ogo.example/1", "https://cdn.example/ogo.jpg", purchase_url=ogo_ticket),
                stored("chillz", "later", "https://chillz.com/he/later", "https://cdn.example/later.jpg"),
                stored("gototlv", "own", "https://chillz.com/he/own", "https://cdn.example/own.jpg"),
            ],
        )
        downloaded = (
            "UPDATE event_images SET downloaded_at = CURRENT_TIMESTAMP WHERE url != 'https://cdn.example/later.jpg'"
        )
        session.execute(text(downloaded))
    service = ScrapeService(settings, db)
    try:
        links = [
            "https://chillz.com/en/spin-me-round",
            ogo_ticket,
            "https://chillz.com/en/later",  # not downloaded yet: the page is fetched
            "https://chillz.com/en/own",  # the source's own event, not another source's
            "https://nothing.example/x",
        ]
        assert service._linked_artwork("gototlv", links) == {
            "chillz.com/spin-me-round": "https://cdn.example/spin.jpg",
            "go-out.co/event/17": "https://cdn.example/ogo.jpg",
        }
        assert service._linked_artwork("gototlv", []) == {}
    finally:
        service.shutdown()
