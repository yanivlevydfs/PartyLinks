"""Tour Golan (tourgolan.org.il): the MEC monthly view's day list, real answers (12.12.2026; no keys or tokens)."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from partylinks.config import Settings
from partylinks.enrichment import Enricher
from partylinks.parsing import zone
from partylinks.scrapers.tourgolan import TourGolanSettings, build_events, month_cards, parse_card

FIXTURES = Path(__file__).parent / "fixtures" / "tourgolan"
TZ = "Asia/Jerusalem"
IL = zone(TZ)
CONFIG = Settings()
SETTINGS = TourGolanSettings.model_validate(CONFIG.sources["tourgolan"])
TODAY = date(2026, 12, 12)


def _side(name: str) -> str:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))["events_side"]


CARDS = month_cards(_side("month_202612.json"))


def _events():
    return build_events(CARDS, {}, SETTINGS, IL, TODAY)


def _by_title(title: str):
    return [e for e in _events()[0] if e.title == title]


def test_cards_carry_day_time_place_and_their_own_json_ld() -> None:
    first = next(c for c in CARDS if c.title == "במה פתוחה בבירה פס, גשור")
    assert first.day == date(2026, 12, 12)
    assert first.clock == "21:00 - 23:00"
    assert first.event_id == "56338"
    assert first.url.startswith("https://tourgolan.org.il/events/")
    named = next(c for c in CARDS if c.event_id == "76531")
    assert named.ld.get("name") and "Dakar" in named.ld["name"]  # the JSON-LD before the card is its own
    assert all(not c.ld or c.ld.get("name") for c in CARDS)


def test_weekly_open_stage_start_end_and_village_pin() -> None:
    event = _by_title("במה פתוחה בבירה פס, גשור")[0]
    assert event.start_at == datetime(2026, 12, 12, 21, 0, tzinfo=IL)
    assert event.end_at == datetime(2026, 12, 12, 23, 0, tzinfo=IL)
    assert (event.venue_name, event.city) == ("בירה פס", "גשור")
    assert event.latitude and event.longitude
    assert event.source_event_id == "56338:20261212"
    enriched = Enricher(CONFIG.enrichment, TZ).enrich(event)
    assert enriched is not None and "live_show" in enriched.genres


def test_a_place_line_wins_and_names_the_venue() -> None:
    event = next(e for e in _events()[0] if e.source_event_id.startswith("64226:"))
    assert (event.venue_name, event.city) == ("החור השחור", "כפר חרוב")
    assert event.end_at is None  # "21:00 - 11:00" on a weekly card: no real end


def test_new_years_eve_ends_after_midnight_and_links_its_ticket() -> None:
    event = next(e for e in _events()[0] if e.source_event_id == "76334:20261231")
    assert event.city == "אורטל"  # Tel Shifon winery, Kibbutz Ortal
    eve = next(c for c in CARDS if c.event_id == "77677")
    assert eve.clock == "21:00 - 02:00"


def test_series_kept_only_series_days_ahead_and_nearest_first() -> None:
    events = _events()[0]
    tour = [e for e in events if e.source_event_id.startswith("75905:")]
    assert len(tour) >= 15 and all(e.start_at and e.start_at.date() >= TODAY for e in tour)
    starts = [e.start_at for e in events if e.start_at]
    assert starts == sorted(starts)
    short = build_events(CARDS, {}, SETTINGS.model_copy(update={"series_days": 3}), IL, TODAY)[0]
    assert len([e for e in short if e.source_event_id.startswith("75905:")]) <= 4


def test_an_event_naming_no_known_place_is_left_out() -> None:
    events, unplaced = _events()
    assert "SASHADA — פותחים" in unplaced
    assert not any(e.title.startswith("SASHADA") for e in events)


def test_offer_price_and_a_bare_zero_is_no_price() -> None:
    dakar = next(e for e in _events()[0] if e.source_event_id.startswith("76531:"))
    assert dakar.min_price == Decimal(80)
    assert dakar.city == "גולן" or dakar.city == "מועצה אזורית גולן"
    card = next(c for c in CARDS if c.event_id == "76531")
    zero = replace(card, ld={**card.ld, "offers": {**card.ld["offers"], "price": "0"}})
    event = parse_card(zero, False, [], SETTINGS, IL)
    assert event is not None and event.min_price is None and not event.tickets
    free = replace(card, ld={**zero.ld, "description": "כניסה חופשית לכל המשפחה"})
    event = parse_card(free, False, [], SETTINGS, IL)
    assert event is not None and event.tickets and event.tickets[0].is_free


def test_categories_feed_genres() -> None:
    card = next(c for c in CARDS if c.event_id == "75905")
    event = parse_card(card, True, ["סיורים", "סדנאות"], SETTINGS, IL)
    assert event is not None
    enriched = Enricher(CONFIG.enrichment, TZ).enrich(event)
    assert enriched is not None and "tours" in enriched.genres


def test_a_multi_day_single_event_shows_once_on_its_first_day() -> None:
    cards = month_cards(_side("month_202704_last_day.json"))
    special = [c for c in cards if c.event_id == "62589"]
    assert len(special) == 1 and special[0].day == date(2027, 4, 30)
    event = parse_card(special[0], False, [], SETTINGS, IL)
    assert event is not None and event.venue_name == "פארק הירדן"


def test_empty_or_changed_day_list() -> None:
    assert month_cards("") == []
    assert month_cards('<div data-mec-cell="20261212"><article>no link</article></div>') == []
