"""Ecstatic Dance Israel (ecstaticdance.co.il): the /e listing and four event pages, real responses (12.12.2026;
no keys or tokens in them)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pytest

from partylinks.config import Settings
from partylinks.enrichment import Enricher
from partylinks.parsing import ParseError, zone
from partylinks.scrapers.ecstaticdance import (
    EcstaticDanceSettings,
    flight,
    listed_centers,
    listed_events,
    parse_event_page,
)

FIXTURES = Path(__file__).parent / "fixtures" / "ecstaticdance"
TZ = "Asia/Jerusalem"
IL = zone(TZ)
CONFIG = Settings()
SETTINGS = EcstaticDanceSettings.model_validate(CONFIG.sources["ecstaticdance"])
SITE = "https://ecstaticdance.co.il/e/"
REGULAR = "cee26567-c406-4b42-a45f-9456dedcd876"
SPECIAL = "1600eef2-4f87-477c-ae81-143fee05d83a"
PRODUCTION = "93d93915-58df-4c82-94f6-a35d2ec15933"
NO_END = "0475cd57-9603-4adc-a37d-fb5514323356"


def _page(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


CENTERS = listed_centers(flight(_page("e_listing.html")))


def _parse(name: str, event_id: str, html: str | None = None):
    return parse_event_page(html or _page(name), event_id, SITE + event_id, CENTERS, SETTINGS, IL)


def test_listing_names_every_coming_event_with_its_start() -> None:
    listed = listed_events(_page("e_listing.html"))
    assert len(listed) == 18
    assert listed[REGULAR] == "2026-12-14T18:00:00+00:00"
    assert listed[PRODUCTION] == "2026-12-17T19:00:00+00:00"
    assert all(listed.values())


def test_listing_centres_carry_the_sites_own_point() -> None:
    by_slug = {c["slug"]: c for c in CENTERS.values()}
    assert by_slug["haifa"]["point"] == {"latitude": 32.7908303, "longitude": 35.0402207}
    assert all(slug in SETTINGS.cities for slug in by_slug)  # every centre has its locality


def test_weekly_dance_start_end_in_israel_place_price_and_genre() -> None:
    event = _parse("event_regular.html", REGULAR)
    assert event is not None
    assert event.title == "Itai Reznik Live"
    assert event.start_at == datetime(2026, 12, 14, 20, 0, tzinfo=IL)  # 18:00Z
    assert event.end_at == datetime(2026, 12, 14, 23, 0, tzinfo=IL)
    assert event.venue_name == "being Wellness"
    assert event.city == "פרדס חנה-כרכור"
    assert (event.latitude, event.longitude) == (32.4722771934333, 34.9813059695766)
    assert event.source_genres == ["אקסטטיק דאנס", "ריקוד קבוע"]
    assert [(t.name, t.price, t.is_sold_out) for t in event.tickets] == [("כרטיס יחיד", Decimal(90), False)]
    assert event.extra["purchase_url"] == SITE + REGULAR
    assert event.description and "Itai Raznik" in event.description
    assert event.images and event.images[0].startswith("https://")
    enriched = Enricher(CONFIG.enrichment, TZ).enrich(event)
    assert enriched is not None
    assert "yoga_wellness" in enriched.genres


def test_a_late_utc_start_lands_on_the_next_israeli_day() -> None:
    html = _page("event_regular.html")
    html = html.replace("2026-12-14T18:00:00+00:00", "2026-12-14T22:00:00+00:00")
    html = html.replace("2026-12-14T21:00:00+00:00", "2026-12-14T23:30:00+00:00")
    event = _parse("event_regular.html", REGULAR, html)
    assert event is not None
    assert event.start_at == datetime(2026, 12, 15, 0, 0, tzinfo=IL)
    assert event.start_at.date().isoformat() == "2026-12-15"
    assert event.end_at == datetime(2026, 12, 15, 1, 30, tzinfo=IL)


def test_special_event_tiers_text_reference_and_djs_no_end_given() -> None:
    event = _parse("event_special.html", SPECIAL)
    assert event is not None
    assert event.start_at == datetime(2026, 12, 12, 19, 0, tzinfo=IL)
    assert event.end_at is None  # the site gives none: enrichment's end rule
    assert event.city == "בית לחם הגלילית"
    tiers = [(t.name, t.price, t.is_sold_out) for t in event.tickets]
    assert tiers[:2] == [("Warming Sun", Decimal(100), True), ("Midnight Moon", Decimal(120), True)]
    assert tiers[2][1] == Decimal(140) and not tiers[2][2]
    assert not any(t.is_free for t in event.tickets)
    assert event.artists == ["BASHER TOE"]
    # The text is a "$1d" reference to its own flight row.
    assert event.description and "Soulful Sessions" in event.description
    assert not event.description.startswith("$")


def test_production_without_centre_takes_the_centre_its_location_names() -> None:
    event = _parse("event_production.html", PRODUCTION)
    assert event is not None
    assert event.venue_name == "being Wellness"
    assert event.city == "פרדס חנה-כרכור"
    assert event.latitude == 32.4722771934333
    assert event.end_at == datetime(2026, 12, 18, 5, 0, tzinfo=IL)  # through the night
    assert event.organizer == "Made in Space"


def test_no_end_on_the_site_stays_none() -> None:
    event = _parse("event_noend.html", NO_END)
    assert event is not None
    assert event.start_at == datetime(2026, 12, 16, 19, 30, tzinfo=IL)
    assert event.end_at is None
    assert event.city == "חיפה"


def test_a_zero_price_without_tiers_is_no_price() -> None:
    html = _page("event_regular.html").replace('\\"cash_price\\":90', '\\"cash_price\\":0')
    event = _parse("event_regular.html", REGULAR, html)
    assert event is not None
    assert event.tickets == []


def test_unpublished_event_is_skipped_quietly() -> None:
    html = _page("event_regular.html").replace('\\"status\\":\\"published\\"', '\\"status\\":\\"cancelled\\"')
    assert _parse("event_regular.html", REGULAR, html) is None


def test_changed_schema_fails_alone() -> None:
    with pytest.raises(ParseError):
        _parse("event_regular.html", REGULAR, "<html><body>nothing</body></html>")
    with pytest.raises(ParseError):
        _parse("event_regular.html", "00000000-0000-0000-0000-000000000000")
