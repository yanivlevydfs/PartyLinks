"""The Cuckoo Theater: the dated shows of its festival page (north-2026), each with its place, length and picture."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from partylinks.config import get_settings
from partylinks.enrichment import Enricher
from partylinks.models import ScrapedEvent
from partylinks.scrapers.cuckoo import CuckooSettings, backgrounds, parse_page

FIXTURES = Path(__file__).parent / "fixtures" / "cuckoo"
URL = "https://www.thecuckootheater.com/north-2026/"
TZ = "Asia/Jerusalem"


def _events(today: date = date(2026, 11, 28)) -> list[ScrapedEvent]:
    settings = CuckooSettings.model_validate(get_settings().sources["cuckoo"])
    pictures = backgrounds((FIXTURES / "post-1742.css").read_text(encoding="utf-8"))
    return parse_page((FIXTURES / "north-2026.html").read_text(encoding="utf-8"), URL, pictures, settings, TZ, today)


def test_every_show_with_its_date_place_and_length() -> None:
    events = _events()
    assert [e.title for e in events] == ["לימינלי", "לא מכניסה את זה הביתה", "בית בעזה", "אחינועם ואני", "איידול"]
    first = events[0]
    assert first.start_at is not None and first.start_at.isoformat() == "2026-12-14T20:00:00+02:00"
    assert first.end_at is not None and first.end_at.isoformat() == "2026-12-14T21:00:00+02:00"  # (60 דק׳)
    assert (first.venue_name, first.city) == ("יד לבנים", "עמק הירדן")  # the line's own words, via the places config
    assert first.address == "יד לבנים, עמק הירדן"  # no guessed street or town
    assert first.extra["purchase_url"] == "https://www.betgabriel.co.il/he/movie/2315"
    assert first.source_genres == ["תיאטרון"] and first.time_known
    second = events[1]
    assert (second.venue_name, second.city) == ("מתנ״ס ראש פינה", "ראש פינה")
    assert (events[2].venue_name, events[2].city) == ("מרכז קהילתי אשכול אביטל", "מרום גולן")  # as munievents has it
    assert second.end_at is not None and second.end_at.isoformat() == "2026-12-20T21:30:00+02:00"  # (120 דק׳)
    assert len({e.source_event_id for e in events}) == len({str(e.url) for e in events}) == 5


def test_each_show_has_its_own_picture() -> None:
    events = _events()
    assert "לימינלי" in events[0].images[0] and "לא-מכניסה" in events[1].images[0]
    assert all(e.images and e.images[0].endswith(".webp") for e in events)
    assert len({e.images[0] for e in events}) == 5  # the block's own background, not the page's og:image


def test_the_date_is_the_nearest_one_and_a_page_without_shows_gives_none() -> None:
    start = _events(date(2026, 12, 20))[0].start_at
    assert start is not None and start.year == 2026  # 14.12 just passed: still this edition
    settings = CuckooSettings.model_validate(get_settings().sources["cuckoo"])
    assert (
        parse_page(
            "<html><body><h2 class='elementor-heading-title'>אודות</h2></body></html>",
            URL,
            {},
            settings,
            TZ,
            date(2026, 11, 28),
        )
        == []
    )


def test_the_site_genre_is_theatre() -> None:
    enricher = Enricher(get_settings().enrichment, TZ)
    for event in _events():
        enriched = enricher.enrich(event)
        assert enriched is not None and "theatre" in enriched.genres, event.title
