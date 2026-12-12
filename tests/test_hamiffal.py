"""HaMiffal (hamiffal.com): the events calendar (page + admin-ajax months), then each event page.

Fixtures (12.12.2026; scripts, styles and links removed, the reCAPTCHA key and the ajax nonce blanked): the events
page with December's calendar (22 dates), January's ajax month (1 date), an empty month, and four event pages: the
upcycling workshop (hours on another weekday), the Bambuzel happening (two Eventer price lines), the Hanukkah fair
(free entry, 10:00–16:00) and the early-music singing lab (12:00–14:00).
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

from partylinks.config import Settings
from partylinks.enrichment import Enricher
from partylinks.models import ScrapedEvent
from partylinks.scrapers import build_scraper
from partylinks.scrapers.hamiffal import HamiffalScraper, HamiffalSettings, calendar_occurrences, parse_page

TZ = "Asia/Jerusalem"
IL = ZoneInfo(TZ)
FIXTURES = Path(__file__).parent / "fixtures" / "hamiffal"
CFG = HamiffalSettings.model_validate(
    {
        "cron": "0 0 * * *",
        "venue_name": "המפעל",
        "address": "המערביים 3",
        "city": "ירושלים",
        "latitude": 31.7769388,
        "longitude": 35.221567,
    }
)


def _html(name: str) -> str:
    return (FIXTURES / f"{name}.html").read_text("utf-8")


def _dates(post_id: str) -> list:
    return [o for o in calendar_occurrences(_html("events"), 2026, 12) if o.post_id == post_id]


def test_calendar_gives_every_dated_entry() -> None:
    december = calendar_occurrences(_html("events"), 2026, 12)
    assert len(december) == 22
    first = december[0]
    assert (first.post_id, first.day, first.title, first.subtitle) == (
        "2341",
        date(2026, 12, 1),
        "מפגשי מחברת",
        "עם עלמה ומיכל",
    )
    january = calendar_occurrences(_html("month_2027_1"), 2027, 1)
    assert [(o.post_id, o.day) for o in january] == [("2393", date(2027, 1, 5))]
    assert calendar_occurrences(_html("month_empty"), 2027, 2) == []


def test_fair_free_with_its_hours() -> None:
    [event] = parse_page(_html("fair"), _dates("2334"), CFG, TZ)
    assert event.title == "הבזק!"
    assert event.start_at == datetime(2026, 12, 18, 10, 0, tzinfo=IL)
    assert event.end_at == datetime(2026, 12, 18, 16, 0, tzinfo=IL)  # "שעות 10:00–16:00"
    assert event.min_price == Decimal(0) and event.tickets[0].is_free  # "הכניסה חופשית"
    assert (event.venue_name, event.address, event.city) == ("המפעל", "המערביים 3", "ירושלים")
    assert event.source_event_id == "2334-202612181000"
    assert event.images and event.images[0].startswith("https://hamiffal.com/wp-content/uploads/")
    assert event.extra["purchase_url"] == "https://hamiffal.com/event/2334/"
    enriched = Enricher(Settings().enrichment, TZ).enrich(event)
    assert enriched is not None and enriched.genres


def test_eventer_prices_and_seller() -> None:
    [event] = parse_page(_html("bambuzel"), _dates("2366"), CFG, TZ)
    assert event.start_at == datetime(2026, 12, 24, 20, 0, tzinfo=IL)
    assert event.end_at is None  # no hours on the page: the end rule fills it
    assert [(t.name, t.price) for t in event.tickets] == [
        ("30 ₪ עד ה-17.12", Decimal(30)),
        ("50 ₪ מה-17.12 או בדלת", Decimal(50)),
    ]
    assert event.extra["purchase_url"] == "https://www.eventer.co.il/bambuzel"
    assert event.description and "הרביעייה של סמי" in event.description


def test_hours_of_another_weekday_are_not_this_dates_end() -> None:
    [event] = parse_page(_html("upcycling"), _dates("2357"), CFG, TZ)
    assert event.start_at == datetime(2026, 12, 4, 10, 0, tzinfo=IL)  # a Friday; the hours line says "ימי שלישי"
    assert event.end_at is None
    assert event.min_price == Decimal(60) and not event.tickets[0].is_free


def test_reversed_hours_and_midnight_placeholder() -> None:
    reversed_line = _html("singing").replace("<p>12:00–14:00</p>", "<p>\u200e14:00–12:00\u200e</p>", 1)
    [event] = parse_page(reversed_line, _dates("2369"), CFG, TZ)
    assert event.end_at == datetime(2026, 12, 25, 14, 0, tzinfo=IL)  # the RTL line typed end first
    [party] = _dates("2368")  # the New Year party: the calendar says "00:00", its no-hour value
    assert party.day == date(2026, 12, 31) and party.clock is None


def test_no_bare_zero_is_free() -> None:
    html = _html("singing")
    [event] = parse_page(html, _dates("2369"), CFG, TZ)
    assert event.end_at == datetime(2026, 12, 25, 14, 0, tzinfo=IL)
    assert event.tickets == [] and event.min_price is None  # no price written: unknown, not free
    zero = html.replace("<p><strong>שעות</strong>", "<p>מחיר: 0₪</p><p><strong>שעות</strong>", 1)
    [event] = parse_page(zero, _dates("2369"), CFG, TZ)
    assert event.min_price is None and not any(t.is_free for t in event.tickets)


def test_run_reads_months_until_empty() -> None:
    scraper = build_scraper("hamiffal", Settings())
    assert isinstance(scraper, HamiffalScraper)
    scraper.http.request_delay_seconds = 0
    months: list[str] = []
    read: list[str] = []
    pages = {"2334": "fair", "2366": "bambuzel", "2357": "upcycling", "2369": "singing"}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/events/":
            return httpx.Response(200, text=_html("events"))
        if path == "/wp-admin/admin-ajax.php":
            form = dict(x.split("=", 1) for x in request.content.decode().split("&"))
            months.append(form["loadmonth"])
            assert form["load_events_nonce"] == "abc123nonce"
            return httpx.Response(200, text=_html("month_2027_1" if form["loadmonth"] == "2027-1" else "month_empty"))
        post = path.strip("/").rsplit("/", 1)[-1]
        read.append(post)
        if post in pages:
            return httpx.Response(200, text=_html(pages[post]))
        return httpx.Response(404)

    async def go() -> list[ScrapedEvent]:
        async with scraper:
            scraper._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
            return [e async for e in scraper.events()]

    events = asyncio.run(go())
    assert "2393" not in read  # January's "קורס" subtitle: a course, never read
    assert not scraper.failures  # the other pages' 404s are skipped quietly
    assert len(months) >= 2 and months[-1] != months[-2]  # stops after two empty months in a row
    assert all(
        e.start_at is not None and e.start_at >= datetime(2026, 12, 12, tzinfo=IL) for e in events
    )  # past dates never read


def test_a_series_package_is_not_one_dates_price() -> None:
    line = "<p>מחיר: 40 ש״ח למפגש או 200 ש״ח לשישה מפגשים</p>"
    html = _html("singing").replace("<p><strong>שעות</strong>", line + "<p><strong>שעות</strong>", 1)
    [event] = parse_page(html, _dates("2369"), CFG, TZ)
    assert event.min_price == Decimal(40) and event.max_price == Decimal(40)
    assert [t.price for t in event.tickets] == [Decimal(40)]
