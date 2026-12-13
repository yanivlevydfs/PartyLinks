"""Western Galilee Now (westgalil.org.il): the events list's JSON route and a festival event page, real answers
(13.12.2026; the page's Google Maps embed key blanked)."""

from __future__ import annotations

import json
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from partylinks.config import Settings
from partylinks.enrichment import Enricher
from partylinks.parsing import zone
from partylinks.scrapers.westgalil import (
    WestGalilSettings,
    build_event,
    events_from_jsonld,
    list_terms,
    page_text,
    parse_card,
    price_tiers,
    registration_days,
    skipped_town,
    town_from_place,
)

FIXTURES = Path(__file__).parent / "fixtures" / "westgalil"
TZ = "Asia/Jerusalem"
IL = zone(TZ)
CONFIG = Settings()
SETTINGS = WestGalilSettings.model_validate(CONFIG.sources["westgalil"])
API = json.loads((FIXTURES / "api_page3.json").read_text(encoding="utf-8"))
PAGE = (FIXTURES / "lotem-winery-live-event.html").read_text(encoding="utf-8")
NAMES = {
    "location": {"lotem": "לוטם", "kfar-vradim": "כפר ורדים", "hanita": "חניתה", "sassa": "סאסא"},
    "evt-type": {"food-culinary": "אוכל וקולינריה", "workshops": "סדנאות", "culture-and-art": "תרבות ואמנות"},
}


def _row(slug: str) -> dict:
    return next(r for r in API["items"] if r["slug"] == slug)


def test_api_page_gives_total_and_cards() -> None:
    assert API["total"] == 33 and API["page"] == 3
    cards = [parse_card(r, SETTINGS) for r in API["items"]]
    assert len(cards) == 9 and all(cards)


def test_card_of_a_main_site_event() -> None:
    card = parse_card(_row("omanya-event"), SETTINGS)
    assert card is not None
    assert card.start == datetime(2026, 12, 25, 10, 0, tzinfo=IL)
    assert card.url == "https://www.westgalil.org.il/evt/omanya-event"
    assert (card.latitude, card.longitude) == (32.84113749999999, 35.1272543)
    assert card.category == "סדנאות"


def test_festival_card_links_to_the_festival_host() -> None:
    card = parse_card(_row("studio-lil-workshop"), SETTINGS)
    assert card is not None
    assert card.url == "https://winterfestival.westgalil.org.il/evt/studio-lil-workshop"
    assert card.brand == "פסטיבל חורף"


def test_event_page_text_days_and_full_event() -> None:
    text = page_text(PAGE)
    assert text and text.startswith("בחוץ דצמבר") and "ארי גורלי" in text
    days = registration_days(PAGE)
    assert days == [
        {
            "key": "2026-12-17-1",
            "iso": "2026-12-17",
            "date": "17.12.2026",
            "weekday": "יום חמישי",
            "times": ["19:00-22:30"],
            "full": False,
            "waitingList": False,
        }
    ]
    row = {
        "slug": "lotem-winery-live-event",
        "title": "פסטיבל חורף ביקב לטם: ארי גורלי, יין חם וערב שכדאי לצאת בשבילו מהבית",
        "subtitle": "מופע סולו אינטימי של ארי גורלי",
        "startsAt": "2026-12-17T19:00:00+02:00",
        "endsAt": "2026-12-17T22:30:00+02:00",
        "termSlugs": {"location": ["lotem"], "evt-type": ["food-culinary"]},
        "place": {"name": "קיבוץ לוטם", "point": {"latitude": 32.8798576, "longitude": 35.3574383}},
        "image": {"url": "https://www.westgalil.org.il/wp-content/uploads/2026/10/Yor-paragraph-text-100.jpg"},
        "category": {"slug": "food-culinary", "name": "אוכל וקולינריה"},
        "price": "60",
        "ctaHref": "/evt/lotem-winery-live-event",
        "festivalSite": "winterfestival",
    }
    card = parse_card(row, SETTINGS)
    assert card is not None
    event = build_event(card, PAGE, NAMES, SETTINGS)
    assert event.source_event_id == "lotem-winery-live-event@202612171900"
    assert event.end_at == datetime(2026, 12, 17, 22, 30, tzinfo=IL)
    assert (event.venue_name, event.city) == ("קיבוץ לוטם", "לוטם")
    assert event.min_price == Decimal(60) and not event.is_sold_out
    assert event.extra["purchase_url"] == "https://winterfestival.westgalil.org.il/evt/lotem-winery-live-event"
    assert event.images == ["https://www.westgalil.org.il/wp-content/uploads/2026/10/Yor-paragraph-text-100.jpg"]
    assert "אוכל וקולינריה" in event.source_genres and "food" in event.source_genres
    enriched = Enricher(CONFIG.enrichment, TZ).enrich(event)
    assert enriched is not None and "food" in enriched.genres


def test_page_jsonld_gives_the_event_when_the_list_lacks_it() -> None:
    events = events_from_jsonld(
        "lotem-winery-live-event",
        "https://winterfestival.westgalil.org.il/evt/lotem-winery-live-event",
        PAGE,
        NAMES,
        SETTINGS,
    )
    assert len(events) == 1
    event = events[0]
    assert event.start_at == datetime(2026, 12, 17, 19, 0, tzinfo=IL)
    assert event.city == "לוטם" and event.latitude == 32.8798576
    assert event.min_price == Decimal(60)


def test_culture_and_art_goes_out_as_its_label_only() -> None:
    card = parse_card(_row("galit-shuster-studio-event"), SETTINGS)
    assert card is not None
    card.terms["evt-type"] = ["culture-and-art"]
    event = build_event(card, "", NAMES, SETTINGS)
    assert "תרבות ואמנות" not in event.source_genres and "culture" in event.source_genres


def test_a_bare_zero_is_no_price_and_free_needs_the_sites_tag() -> None:
    assert price_tiers("0", {}, SETTINGS) == []
    assert price_tiers(None, {"good-to-know": ["free-parking"]}, SETTINGS) == []
    free = price_tiers(None, {"good-to-know": ["free-entry"]}, SETTINGS)
    assert len(free) == 1 and free[0].is_free
    paid = price_tiers("150", {"good-to-know": ["free-entry"]}, SETTINGS)  # the tag beside a price: the price
    assert paid[0].price == Decimal(150) and not paid[0].is_free


def test_town_from_place_line() -> None:
    assert town_from_place("הבוסתן 6, יודפת", SETTINGS) == "יודפת"
    assert town_from_place("קיבוץ לוטם", SETTINGS) == "לוטם"
    assert town_from_place("מרכז מידע לעכו ולגליל המערבי, סלאח א דין, עכו, ישראל", SETTINGS) == "עכו"
    assert town_from_place(None, SETTINGS) is None


def test_arab_society_towns_are_skipped_by_town_or_place_line() -> None:
    assert skipped_town("פסוטה", None, SETTINGS)
    assert skipped_town("כמון", "אוהל אל עין, כמאנה", SETTINGS)  # the town our cities give, the place line names it
    assert not skipped_town("עכו", "עכו העתיקה", SETTINGS) and not skipped_town("לוטם", None, SETTINGS)


def test_list_terms_reads_both_facet_forms() -> None:
    flight_rows = [
        '{"taxonomy":"location","term":{"id":1,"slug":"lotem","name":"לוטם","count":2}}',
        '{"taxonomy":"location","terms":[{"id":2,"slug":"kabri","name":"כברי","count":1}]}',
    ]
    page = "".join(f"<script>self.__next_f.push([1,{json.dumps(r)}])</script>" for r in flight_rows)
    assert list_terms(page) == {"location": {"lotem": "לוטם", "kabri": "כברי"}}


def test_empty_or_changed_answers() -> None:
    assert parse_card({"slug": "x"}, SETTINGS) is None  # no title, no start
    assert registration_days("<html></html>") == []
    assert page_text("<html><body></body></html>") is None
    assert events_from_jsonld("x", "https://www.westgalil.org.il/evt/x", "<html></html>", NAMES, SETTINGS) == []
