"""Drop: sitemap listing and event-page JSON-LD to ScrapedEvent."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from partylinks.config import Settings
from partylinks.event_text import description_layout
from partylinks.models import TicketKind, TierStatus
from partylinks.scrapers.drop import _abroad, _api_tier, parse_event, upcoming_urls, with_api_tickets

TZ = "Asia/Jerusalem"
FIXTURES = Path(__file__).parent / "fixtures/drop"


def test_sitemap_keeps_event_pages_dated_from_now_on() -> None:
    sitemap = (FIXTURES / "sitemap.xml").read_text("utf-8")
    assert upcoming_urls(sitemap, datetime(2026, 10, 20, tzinfo=UTC)) == [
        "https://tdrop.net/events/edb2b19a0dd34733",
        "https://tdrop.net/events/38bcef53e03547ca",
    ]


def test_sitemap_pages_soonest_first_undated_last() -> None:
    sitemap = "".join(
        f"<url><loc>https://tdrop.net/events/{i}</loc>{f'<lastmod>{d}</lastmod>' if d else ''}</url>"
        for i, d in (("aaaaaaaa", "2027-01-05T00:00:00Z"), ("bbbbbbbb", None), ("cccccccc", "2026-11-20T00:00:00Z"))
    )
    assert upcoming_urls(sitemap, datetime(2026, 11, 18, tzinfo=UTC)) == [
        "https://tdrop.net/events/cccccccc",
        "https://tdrop.net/events/aaaaaaaa",
        "https://tdrop.net/events/bbbbbbbb",
    ]


def test_event_page_without_trusting_the_zero_price() -> None:
    url = "https://tdrop.net/events/edb2b19a0dd34733"
    e = parse_event((FIXTURES / "event_edb2b19a0dd34733.html").read_text("utf-8"), url, TZ)
    assert e is not None and e.source_event_id == "edb2b19a0dd34733" and e.title == "🦩TRANCELA⚔️"
    # "2026-11-28T10:00:00.000Z" is the Israeli wall clock written as UTC (the texts say 10:00).
    assert e.start_at is not None and e.start_at.isoformat() == "2026-11-28T10:00:00+02:00"
    assert e.end_at is not None and e.end_at.isoformat() == "2026-11-29T00:00:00+02:00"
    assert e.venue_name == "שטח פרטי - מרכז הארץ" and e.address is None and e.country is None
    assert e.time_zone is None
    assert e.organizer and "Dor’s Tribe" in e.organizer
    assert e.description and e.description.startswith("🦩⚔️ טראנסלה")  # "[HTMLDESC]" prefix dropped
    assert [t.name for t in e.tickets] == ["⚔️כרטיסים ראשונים מוזלים לקהילה וחברים🦩"]
    # Every offer reads price "0": unknown, not free.
    assert e.tickets[0].price is None and e.tickets[0].kind is TicketKind.UNKNOWN and e.min_price is None
    assert e.images[0].startswith("https://aykrrozfnlzuvrqovvlx.supabase.co/storage/")


def test_an_event_abroad_keeps_the_clock_in_its_own_zone() -> None:
    url = "https://tdrop.net/events/38bcef53e03547ca"
    page = (FIXTURES / "event_edb2b19a0dd34733.html").read_text("utf-8")
    page = page.replace("שטח פרטי - מרכז הארץ", "Hilltop - Goa - India").replace(
        '"startDate":"2026-11-28T10:00:00.000Z"', '"startDate":"2026-12-27T10:00:00.000Z"'
    )
    e = parse_event(page, url, TZ)
    assert e is not None and e.country == "IN" and e.time_zone == "Asia/Kolkata"
    assert e.start_at is not None and e.start_at.isoformat() == "2026-12-27T10:00:00+05:30"
    assert e.city == "Goa"  # an event abroad has a city: the place's part GeoNames knows there


def test_sitemap_reads_older_base62_ids_too() -> None:
    sitemap = "<url><loc>https://tdrop.net/events/0Xl3KkiFx0qiZjoe</loc><lastmod>2027-01-05T00:00:00Z</lastmod></url>"
    assert upcoming_urls(sitemap, datetime(2026, 11, 18, tzinfo=UTC)) == ["https://tdrop.net/events/0Xl3KkiFx0qiZjoe"]


def test_api_tiers_give_prices_and_sold_out_rounds() -> None:
    url = "https://tdrop.net/events/edb2b19a0dd34733"
    page = parse_event((FIXTURES / "event_edb2b19a0dd34733.html").read_text("utf-8"), url, TZ)
    assert page is not None
    api = json.loads((FIXTURES / "api_3fecd685ed0449f5.json").read_text("utf-8"))
    e = with_api_tickets(page, api)
    assert [(t.name, t.price, t.status) for t in e.tickets] == [
        ("Sof Heznek 26.11", Decimal(70), TierStatus.SOLD_OUT),
        ("Sof Heznek סבב ב׳", Decimal(85), TierStatus.ON_SALE),
    ]
    assert e.tickets[1].remaining == 25 and not e.is_sold_out
    assert with_api_tickets(page, {}).tickets == page.tickets  # API down or empty: JSON-LD tiers kept
    extras = with_api_tickets(page, {"categories": [{"name": "Trance"}], "minAge": 26})
    assert extras.source_genres == ["trance"]
    assert extras.min_age == 26


def test_api_discount_counts_only_below_price() -> None:
    tier = {"name": "x", "price": 100, "discountedPrice": 80, "status": "current"}
    assert _api_tier(tier).price == 80 and _api_tier(tier).original_price == 100
    assert _api_tier({**tier, "discountedPrice": 0}).price == 100


def test_a_place_named_with_a_foreign_country_last_is_abroad() -> None:
    assert _abroad("Hilltop - Goa - India") == "IN"
    assert _abroad("Pushkar , rajastan , India") == "IN"
    assert _abroad("החרש 8, ישראל") is None
    assert _abroad("ירדן") is None  # one word: a place, not a country


def test_the_city_is_the_places_town_abroad_or_a_kibbutz_of_the_cbs_list() -> None:
    # 19.12.2026 in production: these places named a city, none was stored.
    page = (FIXTURES / "event_edb2b19a0dd34733.html").read_text("utf-8")
    for place, city in [
        ("Goa,india", "Goa"),
        ("Pushkar , rajastan , India", "Pushkar"),
        ("עין החורש", "עין החורש"),
        ("מרכז", None),  # a region only: the location goes to ticket holders
    ]:
        e = parse_event(page.replace("שטח פרטי - מרכז הארץ", place), "https://tdrop.net/events/1a2b3c4d5e6f7a8b", TZ)
        assert e is not None and e.city == city, place


def test_api_description_keeps_the_producers_lines() -> None:
    """HUKIBELFER (/events/fc5503b599d74c71, 4.12.2026): the JSON-LD runs the text into one line; the API has it as
    the producer wrote it, one line per item."""
    url = "https://tdrop.net/events/edb2b19a0dd34733"
    page = parse_event((FIXTURES / "event_edb2b19a0dd34733.html").read_text("utf-8"), url, TZ)
    assert page is not None
    api = json.loads((FIXTURES / "api_fc5503b599d74c71.json").read_text("utf-8"))
    e = with_api_tickets(page, api)
    assert e.description is not None
    assert e.description.startswith("🚨 HUKIBELFER IS COMING 🚨\n\nמי מוכן להרים את צור משה?! 🔥")
    assert "🎧 DJ ומוזיקה מכל הסגנונות\n🔊 סאונד מטורף\n💡 תאורה ואווירת מסיבה" in e.description
    assert "[HTMLDESC]" not in e.description and "<p" not in e.description
    layout = description_layout(e.description, Settings().event_text)
    assert layout is not None and len(layout.blocks) > 4
    assert with_api_tickets(page, {}).description == page.description  # no API text: the JSON-LD's
