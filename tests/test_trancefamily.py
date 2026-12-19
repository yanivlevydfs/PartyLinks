"""#TranceFamily: the MEC sitemap, the event pages' JSON-LD and write-up, trancefamily.net's start times."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

import pytest

from partylinks.config import Settings
from partylinks.enrichment import Enricher
from partylinks.parsing import ParseError
from partylinks.scrapers.trancefamily import (
    TranceFamilySettings,
    parse_page,
    sitemap_slugs,
    slug_is_past,
    slug_order,
    start_times,
)

TZ = "Asia/Jerusalem"
S = TranceFamilySettings(cron="23 4,16 * * *")
FIX = Path(__file__).parent / "fixtures" / "trancefamily"
HAMBURG = "2026-12-26-efx-events-pres-cosmic-gate-giuseppe-ottaviani-hamburg"
EDC = "edc-thailand-2026-phuket"
WROCLAW = "2026-12-19-trance-friends-wroclaw"


def read(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


def page(slug: str, name: str, times: dict[str, datetime] | None = None, categories: list[str] | None = None):
    url = f"{S.site_url}{S.events_path}{slug}/"
    return parse_page(read(name), url, slug, categories or [], times or {}, S, TZ)


def test_the_sitemap_names_every_event_page():
    slugs = sitemap_slugs(read("mec_sitemap.xml"))
    assert len(slugs) == 144
    assert HAMBURG in slugs and EDC in slugs


def test_a_slug_that_starts_with_a_past_date_is_not_read_and_dated_slugs_come_first():
    today = date(2026, 12, 20)
    assert slug_is_past(WROCLAW, today)
    assert not slug_is_past(HAMBURG, today)
    assert not slug_is_past(EDC, today)  # no date in it: the page says
    assert sorted([EDC, HAMBURG, WROCLAW], key=slug_order) == [WROCLAW, HAMBURG, EDC]


def test_the_parties_page_gives_the_start_hours_it_has():
    times = start_times(read("parties_he.html"))
    assert len(times) == 6
    assert times[WROCLAW].isoformat() == "2026-12-19T23:00:00+01:00"
    assert EDC not in times  # no hour on the site
    assert "in-trance-gagarin-2027-01-28" not in times  # intrance.co.il's page, not this site's
    assert start_times("<html></html>") == {}


def test_a_club_night_abroad_is_placed_in_its_country_and_zone():
    e = page(HAMBURG, "event_hamburg.html")
    assert e is not None
    assert e.title == "EFX.EVENTS pres. Cosmic Gate, Giuseppe Ottaviani, Hamburg"
    assert e.venue_name == "H1 Club & Lounge"
    assert (e.city, e.country, e.time_zone) == ("Hamburg", "DE", "Europe/Berlin")
    assert e.start_at is not None and e.start_at.isoformat() == "2026-12-26T00:00:00+01:00"
    assert not e.time_known
    assert e.end_at is None  # one day, no hour: the end rule
    assert e.extra["purchase_url"] == "https://tickets.efx.events/"
    assert e.images == [
        "https://trance-family.com/wp-content/uploads/2026/12/efx-events-pres-cosmic-gate-giuseppe-ottaviani-scaled.jpg"
    ]
    assert e.artists[:2] == ["Cosmic Gate", "Giuseppe Ottaviani"]
    assert e.min_price is None and not e.tickets  # the site lists no prices


def test_the_write_up_is_the_page_text_without_the_site_boxes():
    e = page(HAMBURG, "event_hamburg.html")
    assert e is not None and e.description
    assert e.description.startswith("EFX.EVENTS takes place on December 26, 2026 at H1 Club & Lounge in Hamburg.")
    assert "Funktion-One" in e.description
    assert "Instagram" not in e.description and "Spotify" not in e.description and "Hoodie" not in e.description


def test_an_hour_from_the_parties_page_is_used_in_the_venues_zone():
    times = {HAMBURG: datetime.fromisoformat("2026-12-26T22:00:00+01:00")}
    e = page(HAMBURG, "event_hamburg.html", times)
    assert e is not None and e.time_known
    assert e.start_at is not None and e.start_at.isoformat() == "2026-12-26T22:00:00+01:00"
    other_day = {HAMBURG: datetime.fromisoformat("2026-12-27T22:00:00+01:00")}
    e = page(HAMBURG, "event_hamburg.html", other_day)
    assert e is not None and not e.time_known  # an hour for another day is not this event's


def test_a_festival_over_days_ends_on_its_last_day():
    e = page(EDC, "event_edc.html", categories=["festival"])
    assert e is not None
    assert (e.city, e.country, e.time_zone) == ("Phuket", "TH", "Asia/Bangkok")
    assert e.end_at is not None and e.end_at.isoformat() == "2026-12-20T23:59:00+07:00"
    assert e.source_genres == ["trance", "festival"]
    assert "&friends" not in e.artists


def test_a_cancelled_event_is_skipped_and_a_page_without_an_event_fails():
    html = read("event_hamburg.html").replace(
        '"eventStatus":"https://schema.org/EventScheduled"', '"eventStatus":"https://schema.org/EventCancelled"'
    )
    url = f"{S.site_url}{S.events_path}{HAMBURG}/"
    assert parse_page(html, url, HAMBURG, [], {}, S, TZ) is None
    with pytest.raises(ParseError):
        parse_page("<html></html>", url, HAMBURG, [], {}, S, TZ)


def test_every_event_gets_a_site_genre():
    e = page(HAMBURG, "event_hamburg.html")
    assert e is not None
    settings = Settings()
    assert "trance" in set(Enricher(settings.enrichment, settings.timezone)._detect_genres(e))
