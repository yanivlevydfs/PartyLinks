"""Lehavim community centre: the events page's cards to ScrapedEvent, prices, services skipped."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from partylinks.config import get_settings
from partylinks.enrichment import Enricher
from partylinks.models import TicketTier
from partylinks.scrapers.matnaslehavim import MatnasLehavimSettings, parse_listing, parse_start, set_tiers
from partylinks.scrapers.seller_page import seller_tiers

PAGE = (Path(__file__).parent / "fixtures/matnaslehavim/events.html").read_text("utf-8")
S = MatnasLehavimSettings.model_validate(get_settings().sources["matnaslehavim"])
TZ = "Asia/Jerusalem"
EVENTS = {e.title.strip(): e for e in parse_listing(PAGE, S, TZ)}


def test_every_card_is_read() -> None:
    assert len(EVENTS) == 13  # = the page's "13 אירועים קרובים נמצאו"


def test_tickchak_card() -> None:
    e = EVENTS["מסיבת סילבסטר"]
    assert e.source == "matnaslehavim" and e.source_event_id == "tickchak-117041"
    assert e.url.unicode_string() == "https://matnaslehavim.tickchak.co.il/117041"
    assert e.extra["purchase_url"] == "https://matnaslehavim.tickchak.co.il/117041"
    assert e.start_at is not None and e.start_at.isoformat() == "2026-12-31T21:00:00+02:00" and e.time_known
    assert e.venue_name == "מרכז צעירים באזז להבים" and e.address == "שבעת המינים 1, להבים" and e.city == "להבים"
    assert e.source_genres == ["מסיבה"]
    assert e.images == ["https://www.matnaslehavim.org.il/assets/uploads/img_6afe974fcb8fd.jpeg"]
    assert e.tickets == []  # its Tickchak page's JSON-LD is read in scrape()
    settings = get_settings()
    assert Enricher(settings.enrichment, settings.timezone)._detect_genres(e)


def test_free_badge_and_pinned_place() -> None:
    e = EVENTS["טיול עששיות"]
    assert e.tickets and e.tickets[0].is_free and e.min_price == Decimal(0)
    assert e.latitude == 31.3743473 and e.longitude == 34.817353
    assert e.url.unicode_string() == "https://www.matnaslehavim.org.il/?page=events-activities"
    assert "purchase_url" not in e.extra and len(e.source_event_id) == 12


def test_generic_category_gets_a_label() -> None:
    e = EVENTS["רוברטה גמבריני (ניו יורק) וטמיר הנדלמן (לוס אנגלס)"]
    assert e.source_genres == ["מפגש", "אירועי מרכזים קהילתיים"]
    settings = get_settings()
    assert Enricher(settings.enrichment, settings.timezone)._detect_genres(e)


def test_services_are_skipped_by_title() -> None:
    words = [w.casefold() for w in S.skip_title_words]
    skipped = {t for t in EVENTS if any(w in t.casefold() for w in words)}
    assert skipped == {"מחסן קהילתי", "ספרייה עד הבית", "משחקיית ילדותי"}


def test_placeholder_hour_is_no_hour() -> None:
    start, known = parse_start("30/11/2026 00:01", TZ)
    assert start is not None and start.isoformat() == "2026-11-30T00:00:00+02:00" and not known
    assert parse_start("31/02/2026 20:00", TZ) == (None, False)
    assert parse_start("בקרוב", TZ) == (None, False)


def test_a_bare_zero_is_no_price() -> None:
    """Tickchak's JSON-LD "0" without a free signal gives no price; a tier named free does."""
    page = (
        '<script type="application/ld+json">{"@type": "Event", "name": "x", "offers": '
        '[{"@type": "Offer", "name": "כרטיס", "price": "0", "priceCurrency": "ILS"}]}</script>'
    )
    assert seller_tiers(page, "https://matnaslehavim.tickchak.co.il/1") == []
    free = page.replace('"name": "כרטיס"', '"name": "כניסה חופשית"')
    tiers = seller_tiers(free, "https://matnaslehavim.tickchak.co.il/1")
    assert len(tiers) == 1 and tiers[0].is_free


def test_seller_prices() -> None:
    e = EVENTS["מסיבת סילבסטר"].model_copy(deep=True)
    set_tiers(e, [TicketTier(name="מוקדם", price=Decimal(65)), TicketTier(name="מלא", price=Decimal(80))])
    assert (e.min_price, e.max_price) == (Decimal(65), Decimal(80))
    set_tiers(e, [])
    assert (e.min_price, e.max_price, e.tickets) == (None, None, [])
