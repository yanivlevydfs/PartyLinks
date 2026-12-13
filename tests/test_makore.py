"""Makore: category page JSON-LD to ScrapedEvent."""

from __future__ import annotations

import json
from datetime import UTC, date
from decimal import Decimal
from pathlib import Path
from typing import Any

from partylinks.config import Settings
from partylinks.enrichment import Enricher
from partylinks.scrapers.makore import (
    listing_total,
    parse_item,
    parse_listing,
    room_tenants,
    seller_place,
    soonest_first,
)

TZ = "Asia/Jerusalem"
PAGE = (Path(__file__).parent / "fixtures/makore/nightlife.html").read_text("utf-8")


def test_listing_items_and_category_total() -> None:
    assert len(parse_listing(PAGE)) == 4
    assert listing_total(PAGE) == 239


def test_incomplete_events_completed_soonest_first() -> None:
    events = [e for item in parse_listing(PAGE) if (e := parse_item(item, "חיי-לילה", TZ))]
    undated = events[0].model_copy(update={"start_at": None})
    ordered = soonest_first([undated, *reversed(events)])
    starts = [e.start_at for e in ordered[:-1]]
    assert starts == sorted(starts) and ordered[-1] is undated  # type: ignore[type-var]


def test_item_venue_coordinates_and_box_office() -> None:
    items = parse_listing(PAGE)
    e = parse_item(items[1], "חיי-לילה", TZ)
    assert e is not None and e.source_event_id == "32f2147b" and e.title == "רייב קריאה"
    assert e.start_at is not None and e.start_at.astimezone(UTC).isoformat() == "2026-10-21T17:00:00+00:00"
    assert (e.venue_name, e.address, e.city) == (
        "בית רדיקל",
        "התחייה 27",
        "תל אביב-יפו",
    )  # city suffix dropped
    assert e.latitude == 32.0487236 and e.country is None
    assert e.min_price == Decimal(40) and e.extra["purchase_url"] == "https://radical.org.il/product/reading-rave/"
    assert e.event_types == ["חיי-לילה"] and e.images[0].startswith("https://images.makore.co.il/")
    assert parse_item(items[2], "חיי-לילה", TZ).end_at is not None  # type: ignore[union-attr]


def test_midnight_means_the_site_has_the_date_only() -> None:
    item = parse_listing(PAGE)[1]
    guess = parse_item(item | {"startDate": "2026-11-20T22:00:00Z"}, "חיי-לילה", TZ)  # 00:00 in Israel
    assert guess is not None and guess.time_known is False
    real = parse_item(item | {"startDate": "2026-11-20T20:00:00Z"}, "חיי-לילה", TZ)
    assert real is not None and real.time_known is True
    # Enrichment keeps it, on the right day: it reads the hour off start_at as given.
    settings = Settings()
    enricher = Enricher(settings.enrichment, settings.timezone)
    enricher._categorize_time(guess)
    assert guess.time_known is False and guess.local_date == date(2026, 11, 21)
    enricher._categorize_time(real)
    assert real.time_known is True and real.local_date == date(2026, 11, 20)


def test_place_without_address_and_cancelled_event() -> None:
    items = parse_listing(PAGE)
    e = parse_item(items[0], "חיי-לילה", TZ)
    assert e is not None and e.source_event_id == "25f6fc42" and e.city is None and e.min_price is None
    assert parse_item(items[3], "חיי-לילה", TZ) is None  # EventCancelled, URL without a slug


def test_series_page_lists_its_dates() -> None:
    from partylinks.scrapers.makore import series_links

    item = {"@type": "ListItem", "position": "1", "url": "https://www.makore.co.il/event/flute--c6064335"}
    page = (
        '<script type="application/ld+json">'
        + json.dumps({"@type": "ItemList", "itemListElement": [item, item | {"position": "2"}]})
        + "</script>"
    )
    assert series_links(page) == ["https://www.makore.co.il/event/flute--c6064335"]
    assert series_links("<html></html>") == []


def test_event_page_price_from_the_page_state() -> None:
    from partylinks.scrapers.makore import page_tickets

    # Real RSC state (split over two pushes, as the site does) plus a related event's card.
    page = (Path(__file__).parent / "fixtures/makore/event_page.html").read_text("utf-8")
    assert [(t.name, t.price) for t in page_tickets(page, "450f305d")] == [
        ("מבוגר", Decimal(250)),
        ("ילד", Decimal(220)),
    ]
    assert [t.price for t in page_tickets(page, "0d2b1c3a")] == [Decimal(89)]  # each event its own
    assert page_tickets(page, "ffffffff") == [] and page_tickets("<html></html>", "450f305d") == []


def _state_page(event: dict[str, object]) -> str:
    row = '4a:["$","$L65",null,' + json.dumps({"event": {"id": "abcdef12aa", **event}}, separators=(",", ":")) + "]"
    return "<script>self.__next_f.push([1," + json.dumps(row) + "])</script>"


def test_event_page_price_kinds() -> None:
    from partylinks.scrapers.makore import page_tickets

    def prices(pricing: object, **more: object) -> list[tuple[Decimal | None, bool]]:
        return [(t.price, t.is_free) for t in page_tickets(_state_page({"pricing": pricing, **more}), "abcdef12")]

    assert prices({"kind": "fixed", "amount": 60}) == [(Decimal(60), False)]
    assert prices({"kind": "starting_from", "min": 20}) == [(Decimal(20), False)]
    assert prices({"kind": "range", "min": 0, "max": 44}) == [(Decimal(0), True), (Decimal(44), False)]
    assert prices({"kind": "free"}) == [(Decimal(0), True)]
    assert prices({"kind": "unknown", "rawText": None}, isFree=True) == [(Decimal(0), True)]
    # The site's reader could not file the seller's words, but they state a ticket price.
    assert prices({"kind": "unknown", "rawText": 'מחיר כרטיס:\xa090 ש"ח'}) == [(Decimal(90), False)]
    assert prices({"kind": "unknown", "rawText": None}) == []  # no price anywhere: left unknown
    assert prices(None) == []


def test_every_page_of_a_category_is_read_at_the_first_pages_size(monkeypatch: Any) -> None:
    """Pages of 4 with a stated total of 10: pages 2 and 3 are read too (a fixed 28 for 24 skipped the tail)."""
    import asyncio

    import httpx

    from partylinks.config import HttpSettings
    from partylinks.scrapers.makore import MakoreScraper, MakoreSettings

    settings = MakoreSettings.model_validate(Settings().sources["makore"] or {})
    scraper = MakoreScraper(settings, HttpSettings(), TZ)
    asked: list[int] = []

    async def get_text(url: str, params: dict[str, int] | None = None, **_: object) -> str:
        asked.append((params or {}).get("pages", 1))
        if params and params["pages"] > 3:
            raise httpx.HTTPStatusError("gone", request=httpx.Request("GET", url), response=httpx.Response(404))
        return PAGE.replace("239 ", "10 ", 1)

    monkeypatch.setattr(scraper, "get_text", get_text)
    found = asyncio.run(scraper._category("/browse/category/חיי-לילה"))
    assert sorted(asked) == [1, 2, 3] and len(found) == 12


def test_sport_category_carries_our_sport_word() -> None:
    item = parse_listing(PAGE)[1]
    assert parse_item(item, "פעילות-ספורטיבית", TZ).source_genres == ["ספורט"]  # type: ignore[union-attr]
    assert parse_item(item, "חיי-לילה", TZ).source_genres == []  # type: ignore[union-attr]


def test_a_rooms_bare_name_takes_the_sellers_place() -> None:
    """Hof HaCarmel's hall sells story hours in its room "הספריה"; Makore filed them at "הספריה מצפה רמון"."""
    rooms = room_tenants()
    assert rooms["htc.smarticket.co.il"] == ("היכל התרבות חוף הכרמל", "חוף הכרמל")
    item = parse_listing(PAGE)[1] | {
        "location": {
            "@type": "Place",
            "name": "הספריה מצפה רמון",
            "address": {"streetAddress": "שדרות דוד בן גוריון 16", "addressLocality": "מצפה רמון"},
            "geo": {"latitude": 30.6105762, "longitude": 34.8017096},
        },
        "offers": {"price": "25", "url": "https://htc.smarticket.co.il/event/3661/"},
    }
    e = seller_place(parse_item(item, "ילדים", TZ), rooms)  # type: ignore[arg-type]
    assert (e.venue_name, e.city, e.address, e.latitude, e.longitude) == (
        "היכל התרבות חוף הכרמל",
        "חוף הכרמל",
        None,
        None,
        None,
    )
    assert e.min_price == Decimal(25)
    # A named place in another town stays (a road show), and so does any place of a seller not on the rooms list.
    named = item | {"location": item["location"] | {"name": 'מתנ"ס מצפה רמון'}}
    assert seller_place(parse_item(named, "ילדים", TZ), rooms).city == "מצפה רמון"  # type: ignore[arg-type]
    other = item | {"offers": {"price": "25", "url": "https://kivunimb7.smarticket.co.il/event/1/"}}
    assert seller_place(parse_item(other, "ילדים", TZ), rooms).city == "מצפה רמון"  # type: ignore[arg-type]
