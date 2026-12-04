"""Niko Nitai Theatre: home-page performance links and the event page's JSON-LD to ScrapedEvent."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from partylinks.config import get_settings
from partylinks.enrichment import Enricher
from partylinks.scrapers.nikonitai import NikoNitaiSettings, parse, performance_ids

PAGE = (Path(__file__).parent / "fixtures/nikonitai/event_620.html").read_text("utf-8")
S = NikoNitaiSettings.model_validate(get_settings().sources["nikonitai"])


def test_links_once_each_and_not_plain_pages() -> None:
    html = '<a href="אחדות/?id=620"> <a href="אחדות/?id=621"> <a href="אחדות/?id=620"> <a href="גלריה_ניקו_ניתאי">'
    assert performance_ids(html) == ["620", "621"]


def test_performance() -> None:
    e = parse(PAGE, "620", S, "Asia/Jerusalem")
    assert e is not None and e.source == "nikonitai" and e.title == "אחדות - פסטיבל האזרח כאן"
    assert e.url.unicode_string() == "https://nikonitai.smarticket.co.il/event/620"
    assert e.start_at is not None and e.start_at.isoformat() == "2026-11-30T21:00:00+02:00"
    assert e.end_at is not None and e.end_at.isoformat() == "2026-11-30T21:30:00+02:00"
    assert e.venue_name == "תיאטרון ניקו ניתאי" and e.latitude and e.longitude and e.city
    assert e.min_price == Decimal(0) and e.images and "//uploads" not in e.images[0].split("://", 1)[1]
    settings = get_settings()
    assert Enricher(settings.enrichment, settings.timezone)._detect_genres(e)


def test_page_without_event_is_skipped() -> None:
    assert parse("<html><title>x</title></html>", "307", S, "Asia/Jerusalem") is None


def test_page_details_text_length_doors_and_price_range() -> None:
    """The page's "פרטים נוספים" (cast, creators, synopsis), its length, door time and price range, not only the
    JSON-LD's one line and cheapest price (4.12.2026); the hall's directions and access lines left out."""
    page = (Path(__file__).parent / "fixtures/nikonitai/event_635.html").read_text("utf-8")
    e = parse(page, "635", S, "Asia/Jerusalem")
    assert e is not None and e.title == "המבול"
    text = e.description or ""
    assert text.startswith("סיפור על בגידה, חברות ומחיר הנאמנות\n\nמאת: מיכאל סבסטיאן")
    assert "שחקנים: אבנר מדואל בן יהודה" in text
    assert "במהלך עוד ערב שיגרתי בבר של סטרייטון,\nעימותים קטנים" in text  # its line breaks, no blank lines
    assert text.endswith("משך: שעה ו-15 דקות\nפתיחת דלתות בשעה 20:00")
    assert "הוראות הגעה" not in text and "לקויי שמיעה" not in text
    assert (e.min_price, e.max_price) == (Decimal(45), Decimal(90))
    settings = get_settings()
    assert Enricher(settings.enrichment, settings.timezone)._detect_genres(e) == ["theatre"]
