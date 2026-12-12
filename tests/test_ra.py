"""Resident Advisor (ra.co): the GraphQL answers of RA's two Israeli areas, real responses (12.12.2026; no keys or
tokens in them)."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from partylinks.config import HttpSettings, Settings
from partylinks.enrichment import Enricher
from partylinks.models import ScrapedEvent
from partylinks.parsing import ParseError, zone
from partylinks.scrapers import ra
from partylinks.scrapers.ra import RaScraper, RaSettings, genres_of, parse_event, tickets_of

FIXTURES = Path(__file__).parent / "fixtures" / "ra"
TZ = "Asia/Jerusalem"
IL = zone(TZ)
CONFIG = Settings()
SETTINGS = RaSettings.model_validate(CONFIG.sources["ra"])


def _json(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _events() -> dict[str, dict[str, Any]]:
    rows = _json("listings_42.json")["data"]["eventListings"]["data"]
    return {str(r["event"]["id"]): r["event"] for r in rows}


EVENTS = _events()


def _parse(event_id: str) -> ScrapedEvent:
    event = parse_event(EVENTS[event_id], SETTINGS, IL)
    assert event is not None
    return event


def test_club_night_with_venue_point_and_lineup() -> None:
    e = _parse("2600132")
    assert e.title == "NOMADS flight 003"
    assert str(e.url) == "https://ra.co/events/2600132"
    # The venue's local time, read as Israel time.
    assert e.start_at == datetime(2026, 12, 17, 21, 0, tzinfo=IL)
    assert e.end_at == datetime(2026, 12, 18, 5, 0, tzinfo=IL)
    assert (e.venue_name, e.address, e.city) == ("Hive", "Rothschild 33 Tel Aviv, Israel", "תל אביב")
    assert (e.latitude, e.longitude) == (32.063855, 34.773505)
    assert e.source_genres == ["techno", "house"]
    assert e.min_age == 20
    assert e.image_url and e.image_url.startswith("https://images.ra.co/")
    assert e.description and "NOMADS AIRLINES" in e.description and "Lineup:" in e.description
    assert "**" not in e.description
    # RA's cost "50" names no currency: no price.
    assert e.tickets == [] and e.min_price is None
    assert "purchase_url" not in e.extra  # RA sells no ticket for it


def test_placeholder_point_is_dropped_and_address_kept() -> None:
    e = _parse("2333087")  # Sexy Fish: RA's point is 32, 35
    assert (e.latitude, e.longitude) == (None, None)
    assert e.address == "Nachalat Binyamin St. 63, Tel-Aviv, Israel"
    assert e.venue_name == "Sexy Fish"


def test_country_area_event_gets_artists_from_lineup_tags() -> None:
    e = _parse("2606552")  # area "All": the city comes from the address in enrichment
    assert e.city is None and e.address == "Kibbutz Galuyot Rd 13, Tel Aviv-Yafo"
    assert e.artists == ["Alina Vorko"]
    assert e.start_at == datetime(2027, 1, 15, 23, 59, tzinfo=IL)


def test_tba_venue_keeps_the_area_city_only() -> None:
    e = _parse("2600659")  # Tel Aviv Pride: "TBA - Tel Aviv", point 0,0
    assert (e.venue_name, e.address, e.latitude) == (None, None, None)
    assert e.city == "תל אביב"
    assert e.end_at == datetime(2027, 6, 25, 6, 0, tzinfo=IL)
    assert e.tickets == []  # cost "₪" alone


def test_promoter_placeholder_is_skipped() -> None:
    assert parse_event(EVENTS["2417857"], SETTINGS, IL) is None  # "zygo events" at TBA


def test_cost_text() -> None:
    assert tickets_of("50") == [] and tickets_of("0") == [] and tickets_of("₪") == [] and tickets_of(None) == []
    assert [t.price for t in tickets_of("₪80")] == [Decimal(80)]
    assert [t.price for t in tickets_of("60 NIS / 80 NIS at the door")] == [Decimal(60), Decimal(80)]
    free = tickets_of("Free")
    assert len(free) == 1 and free[0].is_free


def test_labels_replace_misread_genres() -> None:
    raw = {"genres": [{"name": "Ghetto Tech"}, {"name": "Dub Techno"}, {"name": "Acid"}, {"name": "House"}]}
    assert genres_of(raw, SETTINGS) == ["electronic", "techno", "house"]


def test_every_event_gets_a_site_genre() -> None:
    enricher = Enricher(CONFIG.enrichment, TZ)
    for event_id in ("2600132", "2333087", "2606552", "2600659"):
        enriched = enricher.enrich(_parse(event_id))
        assert enriched is not None and enriched.genres, event_id


def test_changed_schema() -> None:
    raw = {**EVENTS["2600132"], "id": 2600132, "genres": None, "images": None, "artists": None}
    e = parse_event(raw, SETTINGS, IL)
    assert e is not None and e.source_event_id == "2600132" and e.source_genres == []
    with pytest.raises(ParseError):
        parse_event({**EVENTS["2600132"], "startTime": None, "date": None}, SETTINGS, IL)


def test_scrape_merges_areas_and_days(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ra, "is_current", lambda *_a, **_k: True)  # the fixture's dates pass; the merge does not
    answers = {"Areas": _json("areas.json"), 42: _json("listings_42.json"), 413: _json("listings_413.json")}

    async def fake_post_json(url: str, *, json: dict[str, Any], **_: object) -> Any:
        assert url == "https://ra.co/graphql"
        if "country(" in json["query"]:
            return answers["Areas"]
        return answers[json["variables"]["filters"]["areas"]["eq"]]

    scraper = RaScraper(SETTINGS, HttpSettings(), TZ)
    scraper.post_json = fake_post_json  # type: ignore[method-assign]

    async def collect() -> list[ScrapedEvent]:
        return [e async for e in scraper.scrape()]

    events = asyncio.run(collect())
    # 11 + 10 listings: 5 events (Pride listed once a day, all of Tel Aviv's inside the country's), one placeholder.
    assert sorted(e.source_event_id for e in events) == ["2333087", "2600132", "2600659", "2606552"]
    starts = [e.start_at for e in events if e.start_at is not None]
    assert len(starts) == 4 and starts == sorted(starts)  # nearest first


def test_empty_listing() -> None:
    empty = {"data": {"eventListings": {"totalResults": 0, "data": []}}}

    async def fake_post_json(url: str, *, json: dict[str, Any], **_: object) -> Any:
        return _json("areas.json") if "country(" in json["query"] else empty

    scraper = RaScraper(SETTINGS, HttpSettings(), TZ)
    scraper.post_json = fake_post_json  # type: ignore[method-assign]

    async def collect() -> list[ScrapedEvent]:
        return [e async for e in scraper.scrape()]

    assert asyncio.run(collect()) == []
