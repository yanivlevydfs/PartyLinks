"""SPNI (teva.org.il): the activities listing, five activity pages and four of the per-date ticket answers, real
pages (13.12.2026; scripts, styles and navigation trimmed, the WordPress nonces and the GTM id blanked)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from pathlib import Path

from selectolax.lexbor import LexborHTMLParser

from partylinks.config import Settings
from partylinks.enrichment import Enricher
from partylinks.parsing import zone
from partylinks.scrapers.teva import (
    Card,
    TevaSettings,
    build_event,
    find_place,
    labels,
    members_only,
    parse_date_option,
    parse_listing,
    parse_product,
    parse_tickets,
)

FIXTURES = Path(__file__).parent / "fixtures" / "teva"
IL = zone("Asia/Jerusalem")
CONFIG = Settings()
SETTINGS = TevaSettings.model_validate(CONFIG.sources["teva"])
CARDS = parse_listing((FIXTURES / "activities.html").read_text(encoding="utf-8"), SETTINGS.site_url)


def _card(slug: str) -> Card:
    return next(c for c in CARDS if c.slug == slug)


def _product(slug: str):
    product = parse_product((FIXTURES / f"{slug}.html").read_text(encoding="utf-8"), IL)
    assert product is not None
    return product


def _tickets(name: str):
    return parse_tickets((FIXTURES / f"tickets_{name}.html").read_text(encoding="utf-8"))


def test_listing_has_every_card_with_its_tags() -> None:
    assert len(CARDS) == 40
    first = CARDS[0]
    assert first.slug == "carmel-zaparut-thirdage"
    assert first.url == "https://www.teva.org.il/product/carmel-zaparut-thirdage"
    assert first.title == "סיור אמצע שבוע בפארק הצפרות מעגן מיכאל"
    assert "בהנחה לחברים" in first.tags
    members = [c.slug for c in CARDS if members_only(c.tags, [], SETTINGS)]
    assert len(members) == 8 and all(s.startswith("friends-") for s in members)


def test_members_only_page_is_skipped_by_its_category_too() -> None:
    product = _product("friends-kavara")
    assert "friends-only" in product.terms
    assert members_only([], product.terms, SETTINGS)
    assert not members_only([], _product("carmel-zaparut-thirdage").terms, SETTINGS)


def test_courses_and_class_series_left_out_by_title() -> None:
    words = [w.lower() for w in SETTINGS.skip_title_words]
    skipped = {c.slug for c in CARDS if any(w in c.title.lower() for w in words)}
    assert skipped == {
        "carmel-painting-course",
        "carmel-zaparut-tubua",
        "nofesh-chug-golan",
        "zaparut-carmel-hug-kids-year",
    }


def test_every_date_of_the_picker_with_its_range_the_page_writes_end_first() -> None:
    product = _product("carmel-zaparut-thirdage")
    assert product.product_id == "836276"
    assert product.categories == ["פארק הצפרות מעגן מיכאל"]
    assert [(d.index, d.start, d.end) for d in product.dates] == [
        ("7", datetime(2026, 12, 15, 10, 0, tzinfo=IL), datetime(2026, 12, 15, 12, 0, tzinfo=IL)),
        ("8", datetime(2026, 12, 22, 10, 0, tzinfo=IL), datetime(2026, 12, 22, 12, 0, tzinfo=IL)),
        ("9", datetime(2026, 12, 29, 10, 0, tzinfo=IL), datetime(2026, 12, 29, 12, 0, tzinfo=IL)),
    ]
    assert product.image and product.image.startswith("https://www.teva.org.il/app/uploads/")


def test_sold_out_dates_and_a_stay_over_two_days() -> None:
    free = _product("carmel-park-zaparut-free")
    assert len(free.dates) == 15
    assert free.dates[0].sold_out and not free.dates[1].sold_out  # the picker's "end" class
    stay = _product("nofesh-alon-tavor-purim")
    assert [(d.start, d.end) for d in stay.dates] == [
        (datetime(2027, 3, 23, 12, 0, tzinfo=IL), datetime(2027, 3, 24, 13, 0, tzinfo=IL))
    ]


def test_an_option_without_a_date_is_no_date() -> None:
    node = LexborHTMLParser('<div class="option" value="3" data-value="בקרוב">בקרוב</div>').css_first("div")
    assert node is not None
    assert parse_date_option(node, IL) is None


def test_tickets_price_members_price_and_sold_out() -> None:
    one = _tickets("thirdage_7")
    assert [(t.name, t.price) for t in one.tiers] == [("מבוגרים", Decimal(30)), ("מבוגרים - מחיר לחברים", Decimal(25))]
    assert not one.sold_out
    gone = _tickets("soldout")
    assert gone.sold_out
    assert (gone.tiers[0].name, gone.tiers[0].price) == ("מבוגרים", Decimal(70))
    assert parse_tickets("").tiers == []


def test_bird_park_tour_has_its_name_council_and_pin() -> None:
    card, product = _card("carmel-zaparut-thirdage"), _product("carmel-zaparut-thirdage")
    event = build_event(card, product, product.dates[0], _tickets("thirdage_7"), SETTINGS)
    assert event.source_event_id == "836276:202612151000"
    assert event.start_at == datetime(2026, 12, 15, 10, 0, tzinfo=IL)
    assert event.end_at == datetime(2026, 12, 15, 12, 0, tzinfo=IL)
    assert (event.venue_name, event.city) == ("פארק הצפרות מעגן מיכאל", "מועצה אזורית חוף הכרמל")
    # tiuli's point for the park, never the kibbutz centre
    assert (event.latitude, event.longitude) == (32.55871, 34.917816)
    assert (event.min_price, event.max_price) == (Decimal(25), Decimal(30))
    assert event.organizer == "החברה להגנת הטבע"
    assert event.description and "קהל יעד:" in event.description


def test_a_zero_is_free_only_when_the_card_says_so() -> None:
    card, product = _card("carmel-park-zaparut-free"), _product("carmel-park-zaparut-free")
    assert "ללא עלות, בהרשמה מראש" in card.tags
    event = build_event(card, product, product.dates[1], _tickets("free_5"), SETTINGS)
    assert [(t.price, t.is_free) for t in event.tickets] == [(Decimal(0), True)]
    plain = Card(card.slug, card.url, "בוקר פתוח", None, ["בהנחה לחברים"], None)
    product.title = "בוקר פתוח בפארק הצפרות מעגן מיכאל"
    bare = build_event(plain, product, product.dates[1], _tickets("free_5"), SETTINGS)
    assert bare.tickets == [] and bare.min_price is None  # a bare 0 is no price
    first = build_event(card, product, product.dates[0], None, SETTINGS)
    assert first.is_sold_out


def test_members_free_tag_is_not_free() -> None:
    card = Card("x", "https://www.teva.org.il/product/x", "נחל", None, ["בחינם לחברים!"], None)
    product = _product("carmel-park-zaparut-free")
    product.title = "נחל סעדיה"
    event = build_event(card, product, product.dates[1], _tickets("free_5"), SETTINGS)
    assert event.tickets == []


def test_stay_at_the_field_school_is_pinned_with_its_council() -> None:
    card, product = _card("nofesh-alon-tavor-purim"), _product("nofesh-alon-tavor-purim")
    event = build_event(card, product, product.dates[0], _tickets("purim_1"), SETTINGS)
    assert event.venue_name == "בית ספר שדה אלון תבור"
    assert event.city == "מועצה אזורית הגליל התחתון"
    assert (event.latitude, event.longitude) == (32.7054778, 35.4033006)
    assert event.min_price == Decimal(286) and event.max_price == Decimal(504)


def test_workshop_that_is_no_walk_is_a_workshop_not_a_tour() -> None:
    product = _product("family-mud-carmel")
    assert labels(product, SETTINGS) == ["משפחות", "סדנה"]
    place = find_place(product, _card("family-mud-carmel"), SETTINGS)
    assert place is not None and place.venue_name == "בית ספר שדה חוף הכרמל"


def test_genres_from_the_site_categories() -> None:
    enricher = Enricher(CONFIG.enrichment, "Asia/Jerusalem")
    tour = _product("carmel-park-zaparut-free")
    event = build_event(_card("carmel-park-zaparut-free"), tour, tour.dates[1], _tickets("free_5"), SETTINGS)
    enriched = enricher.enrich(event)
    assert enriched is not None and "tours" in enriched.genres
    purim = _product("nofesh-alon-tavor-purim")
    event = build_event(_card("nofesh-alon-tavor-purim"), purim, purim.dates[0], _tickets("purim_1"), SETTINGS)
    enriched = enricher.enrich(event)
    assert enriched is not None and {"tours", "kids", "purim"} <= set(enriched.genres)


def test_empty_listing() -> None:
    assert parse_listing("<html><body></body></html>", SETTINGS.site_url) == []
    assert parse_product("<html><body><h1>x</h1></body></html>", IL) is None


def test_fish_ponds_are_no_pool() -> None:
    product = _product("carmel-zaparut-thirdage")
    product.title = "טיול בעגלת טרקטור בין בריכות הדגים של מעגן מיכאל"
    event = build_event(_card("carmel-zaparut-thirdage"), product, product.dates[0], None, SETTINGS)
    enriched = Enricher(CONFIG.enrichment, "Asia/Jerusalem").enrich(event)
    assert enriched is not None and "pools" not in enriched.genres and "tours" in enriched.genres
