"""GETIN: api-new.getin.xyz's events list, event detail and tickets to ScrapedEvent; artist pages to lineups and
profiles; venue profiles; GETIN's categories to our genres. Fixtures saved from production on 18.12.2026."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from decimal import Decimal
from functools import cache
from pathlib import Path
from typing import Any

import httpx
import pytest

from partylinks.config import Settings
from partylinks.enrichment import Enricher
from partylinks.models import ScrapedEvent, TierStatus
from partylinks.scrapers import configured_sources, getin
from partylinks.scrapers.getin import (
    GetinScraper,
    GetinSettings,
    artist_pages,
    event_rows,
    genre_labels,
    parse_artist_page,
    parse_event,
    tiers,
    venue_of,
    with_artists,
)
from partylinks.venue_profiles import VENUE_PROFILE

TZ = "Asia/Jerusalem"
SITE = "https://get-in.com"
S = GetinSettings(cron="42 7,19 * * *")
FIXTURES = Path(__file__).parent / "fixtures/getin"
NOW = datetime(2026, 12, 18, 10, tzinfo=UTC)  # the day the fixtures were saved


def _json(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _page(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def _row(event_id: int) -> dict[str, Any]:
    return next(r for r in event_rows(_json("events.json")) if r["event_id"] == event_id)


def _event(event_id: int) -> ScrapedEvent:
    e = parse_event(_row(event_id), _json(f"event_{event_id}.json"), _json(f"tickets_{event_id}.json"), S, TZ)
    assert e is not None
    return e


@cache
def _enricher() -> Enricher:
    settings = Settings()
    return Enricher(settings.enrichment, settings.timezone)


def _genres(source_genres: list[str], title: str = "Saturday") -> set[str]:
    event = ScrapedEvent(
        source="getin", source_event_id="1", url=f"{SITE}/event/1", title=title, country="US",
        time_zone="America/New_York", city="Miami", source_genres=source_genres,
        start_at=datetime(2027, 1, 9, 22, tzinfo=getin.zone("America/New_York")),
    )  # fmt: skip
    enriched = _enricher().enrich(event)
    assert enriched is not None
    return set(enriched.genres)


# ------------------------------------------------------------------ the API
def test_rows_once_per_id_and_an_empty_or_changed_answer_gives_none() -> None:
    rows = _json("events.json")["data"]
    assert [r["event_id"] for r in event_rows({"data": [*rows, rows[0]]})] == [r["event_id"] for r in rows]
    assert event_rows({"events": []}) == [] and event_rows({"data": {"x": 1}}) == [] and event_rows(None) == []


def test_event_abroad_in_the_venue_zone_with_its_venue_price_and_categories() -> None:
    e = _event(41607)
    assert e.title == "Dixon / Maceo Plex / Mano Le Tough" and str(e.url) == f"{SITE}/event/41607"
    assert e.start_at is not None and e.start_at.isoformat() == "2027-01-02T21:00:00-08:00" and e.end_at is not None
    assert (e.country, e.time_zone, e.city) == ("US", "America/Los_Angeles", "Los Angeles")
    assert e.latitude is not None and e.longitude is not None and e.venue_name and e.address
    assert e.currency == "USD" and e.min_price == Decimal(80) and e.tickets[0].price == Decimal(80)
    assert e.source_genres == ["techno", "melodic", "house", "nightlife"]
    assert e.description and e.images and e.images[0].startswith("https://static.getin.xyz/")


def test_israeli_event_has_no_country_and_its_hebrew_city() -> None:
    e = _event(41684)
    assert e.country is None and e.time_zone is None and e.city == "ראשון לציון"
    assert e.start_at is not None and e.start_at.isoformat() == "2026-12-13T19:15:00+02:00"
    assert e.currency == "ILS" and e.min_price is not None
    assert e.source_genres == ["kids"]  # "חוויה משפחתית ... ההורים והילדים": a family morning, not a club night
    enriched = _enricher().enrich(e)
    assert enriched is not None and "nightclubs" not in enriched.genres


def test_rsvp_ticket_is_free_entry_and_a_regular_one_its_price() -> None:
    e = _event(41641)
    free = [t for t in e.tickets if t.is_free]
    assert [t.name for t in free] == ["RSVP (Entry before 5pm)", "RSVP (Entry after 9pm)"]
    assert all(t.price == 0 for t in free) and e.min_price == Decimal(17) and e.currency == "USD"


def test_a_bare_zero_is_no_price_and_sold_out_is_sold_out() -> None:
    answer = {"data": {"tickets": [
        {"id": 1, "name": "GA", "price": 0, "isRegularTicketType": True, "isActive": True},  # 0 = unknown
        {"id": 2, "name": "Donation", "price": 0, "isDonationTicketType": True},
        {"id": 3, "name": "VIP", "price": 120, "isRegularTicketType": True, "isSoldOut": True},
        {"id": 4, "name": "Soon", "price": 50, "isRegularTicketType": True, "isComingSoon": True},
    ]}}  # fmt: skip
    out = tiers(answer, "USD")
    assert [(t.name, t.price, t.status) for t in out] == [
        ("VIP", Decimal(120), TierStatus.SOLD_OUT),
        ("Soon", Decimal(50), TierStatus.COMING_SOON),
    ]
    assert tiers({"data": {"tickets": "x"}}, "USD") == [] and tiers(None, "USD") == []


def test_no_tickets_answer_takes_the_events_own_price_range() -> None:
    e = parse_event(_row(41607), _json("event_41607.json"), None, S, TZ)
    assert e is not None and e.min_price == Decimal(80) and e.currency == "USD"


def test_sold_out_event_without_tickets_has_no_price() -> None:
    e = _event(41615)
    assert e.min_price is None and e.tickets == [] and e.currency == "ILS"


def test_event_without_a_venue_takes_its_country_from_its_zone() -> None:
    e = _event(41637)
    assert e.venue_name is None and e.country == "UY" and e.time_zone == "America/Montevideo"


def test_ended_or_dateless_events_are_none() -> None:
    detail = _json("event_41607.json")
    ended = {"data": {**detail["data"], "type": {"is_ended": True}}}
    assert parse_event(_row(41607), ended, None, S, TZ) is None
    bare = {"event_id": 9, "title": "x"}
    assert parse_event(bare, {"data": {"title": "x"}}, None, S, TZ) is None


def test_the_platforms_test_listings_are_skipped_by_title() -> None:
    words = configured_sources(Settings())["getin"].skip_title_words
    title = _row(41288)["title"]  # "ChatGPT Review: Live Night (for testing)"
    assert any(w.casefold() in title.casefold() for w in words)


# ------------------------------------------------------------------ categories
# Every GETIN category (api-new /categories, 18.12.2026) -> our genres.
CATEGORY_GENRES = {
    "Techno": {"techno"},
    "Pacha": {"nightclubs"},  # Pacha's club nights
    "New Year's Eve": {"holidays", "new_year_eve"},
    "Melodic": {"melodic_techno"},
    "Latin House": {"house"},
    "Afro House": {"afro_house", "house"},
    "Tech House": {"house", "tech_house"},
    "House": {"house"},
    "Travel destinations": set(),  # where, not what: no genre
    "Live Shows": {"live_show"},
    "Nightlife": {"nightclubs"},
    "Festivals": {"festival"},
    "Experiences": set(),  # no genre
}


def test_the_fixture_holds_every_getin_category() -> None:
    names = {next(t["name"] for t in c["titles"] if t["lang"] == "en") for c in _json("categories.json")["data"]}
    assert names == set(CATEGORY_GENRES)


@pytest.mark.parametrize(("category", "genres"), CATEGORY_GENRES.items())
def test_each_getin_category_maps_to_its_genre(category: str, genres: set[str]) -> None:
    assert _genres(genre_labels([category], S)) == genres


def test_category_labels_lower_case_once_each() -> None:
    assert genre_labels(["Indie Dance", "Techno", "techno", " ", "House"], S) == ["indiedance", "techno", "house"]
    assert _genres(genre_labels(["afro tech"], S)) == {"afro_house", "house"}  # not hi-tech


# ------------------------------------------------------------------ artists and venues
def test_sitemap_artist_pages() -> None:
    assert sorted(artist_pages(_page("sitemap.xml"), SITE)) == [f"{SITE}/artist/dixon", f"{SITE}/artist/solomun"]
    assert artist_pages(_page("sitemap.xml"), "https://other.example") == []


def test_artist_page_profile_and_its_own_upcoming_events() -> None:
    page = parse_artist_page(_page("artist_dixon.html"), f"{SITE}/artist/dixon?seller_code=getin")
    assert page is not None and page.events == ("41607",)
    p = page.profile
    assert p.name == "Dixon" and p.profile_url == f"{SITE}/artist/dixon" and p.image_url
    assert p.spotify_url and "spotify.com" in p.spotify_url
    assert parse_artist_page("<html>no state</html>", f"{SITE}/artist/x") is None


def test_lineup_genres_stand_in_only_for_the_default_genre() -> None:
    page = parse_artist_page(_page("artist_dixon.html"), f"{SITE}/artist/dixon")
    assert page is not None
    e = with_artists(_event(41607), [page.profile], S)
    assert e.artists == ["Dixon"] and e.source_genres == ["techno", "melodic", "house", "nightlife"]
    bare = _event(41684).model_copy(update={"source_genres": [S.default_genre]})
    metal = page.profile.__class__(name="X", source="getin", genre="christian metal")
    assert with_artists(bare, [metal], S).source_genres == [S.default_genre]


def test_a_venue_that_is_its_city_alone_has_no_name_no_point_and_no_profile() -> None:
    city = {"name": "Tel Aviv-Yafo, Israel", "slug": "tel-aviv-yafo-israel", "address": "Tel Aviv-Yafo, Israel, IL",
            "city": "Tel Aviv-Yafo", "country_code": "IL", "lat": "32.0852999", "lon": "34.7817676"}  # fmt: skip
    detail = _json("event_41607.json")
    e = parse_event(_row(41607), {"data": {**detail["data"], "venue": city}}, None, S, TZ)
    assert e is not None and e.city == "Tel Aviv-Yafo" and e.venue_name is None and e.latitude is None
    assert venue_of(city, S) is None


def test_venue_profile() -> None:
    v = venue_of(_json("event_41607.json")["data"]["venue"], S)
    assert v is not None and v.key.startswith("getin-") and v.profile_url and v.profile_url.startswith(f"{SITE}/venue/")
    assert v.latitude is not None and venue_of(None, S) is None


# ------------------------------------------------------------------ one run
def _run(
    monkeypatch: pytest.MonkeyPatch, list_answer: Any = None
) -> tuple[GetinScraper, list[ScrapedEvent], list[str]]:
    monkeypatch.setattr(getin, "_now", lambda: NOW)
    fast = {"request_delay_seconds": 0, "backoff_seconds": 0, "concurrency": 4}
    scraper = GetinScraper(GetinSettings(cron="42 7,19 * * *", http=fast), Settings().http, TZ)
    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        asked.append(f"{request.url.host}{path}")
        if path == "/api/events":
            return httpx.Response(200, json=list_answer if list_answer is not None else _json("events.json"))
        if path.startswith("/api/events/"):
            parts = path.split("/")
            name = f"tickets_{parts[3]}.json" if path.endswith("/tickets") else f"event_{parts[3]}.json"
            return httpx.Response(200, json=_json(name)) if (FIXTURES / name).exists() else httpx.Response(404)
        if path == "/sitemap.xml":
            return httpx.Response(200, text=_page("sitemap.xml"))
        if path == "/artist/dixon":
            return httpx.Response(200, text=_page("artist_dixon.html"))
        return httpx.Response(404)

    async def go() -> list[ScrapedEvent]:
        async with scraper:
            scraper._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
            return [e async for e in scraper.events()]

    return scraper, asyncio.run(go()), asked


def test_a_run_reads_the_list_each_event_and_the_artist_pages(monkeypatch: pytest.MonkeyPatch) -> None:
    scraper, events, asked = _run(monkeypatch)
    by_id = {e.source_event_id: e for e in events}
    assert "41288" not in by_id  # the platform's own test listing
    assert {"41607", "41641", "41637", "41615"} <= set(by_id)
    assert "41684" not in by_id  # on sale from 13.12 to 26.12: a span the retention rules do not list
    assert by_id["41607"].artists == ["Dixon"] and by_id["41641"].artists == []
    assert by_id["41607"].extra.get(VENUE_PROFILE, "").startswith("getin-")
    assert "api-new.getin.xyz/api/events/41607/tickets" in asked and "get-in.com/artist/dixon" in asked
    assert any(p.key == by_id["41607"].extra[VENUE_PROFILE] for p in scraper.venue_profiles)


def test_an_empty_list_fails_the_run(monkeypatch: pytest.MonkeyPatch) -> None:
    from partylinks.parsing import ParseError

    with pytest.raises(ParseError):
        _run(monkeypatch, {"data": []})
