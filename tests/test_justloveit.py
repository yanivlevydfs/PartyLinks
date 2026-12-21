import json
from pathlib import Path

from partylinks.config import Settings
from partylinks.enrichment import Enricher
from partylinks.scrapers.justloveit import JustLoveItSettings, Venue, parse_event

TZ = "Asia/Jerusalem"
ROWS = json.loads((Path(__file__).parent / "fixtures" / "justloveit" / "events.json").read_text(encoding="utf-8"))
MINUS = next(r for r in ROWS if r["id"].endswith("fd36"))
S = JustLoveItSettings(
    cron="0 0 * * *",
    page_slugs={"6afee632dd07a58104f8fd36": "nye-minus"},
    venues={"מינוס וואן": Venue(venue_name="מינוס וואן", address="קינג ג'ורג' 48, תל אביב-יפו", city="תל אביב-יפו")},
)


def test_the_minus_one_party_is_minus_one_from_doors_to_end_next_morning() -> None:
    event = parse_event(MINUS, S, TZ)
    assert event is not None
    assert str(event.url) == "https://justloveit.co.il/events/nye-minus/"
    assert event.title == "MILLENNIUM NIGHT — NEW YEAR’S EVE OF JUSTLOVEIT | מינוס וואן"
    assert (event.venue_name, event.address, event.city) == ("מינוס וואן", "קינג ג'ורג' 48, תל אביב-יפו", "תל אביב-יפו")
    assert event.start_at and event.start_at.isoformat() == "2026-12-31T22:30:00+02:00"
    assert event.end_at and event.end_at.isoformat() == "2027-01-01T03:30:00+02:00"
    assert [(t.name, t.price) for t in event.tickets] == [("כרטיס", 143)]
    assert event.extra["purchase_url"] == "https://go-out.co/event/1795013598608"
    assert event.organizer == "JustLoveIt Productions"
    assert event.images == [MINUS["image_url"]]


def test_audience_leads_and_placeholders_are_dropped() -> None:
    event = parse_event(MINUS, S, TZ)
    assert event is not None and event.description
    assert event.description.startswith("קהל: י׳–י״ב ומלש״בים\nכניסה אחרונה: 00:30")
    assert "יפורסמו בקרוב" not in event.description and "יתווספו כאן" not in event.description
    assert "קהל: י׳ | י״א | י״ב | מלש״בים" in event.description


def test_genres_youth_party_and_new_years_eve() -> None:
    event = parse_event(MINUS, S, TZ)
    assert event is not None
    settings = Settings()
    enriched = Enricher(settings.enrichment, settings.timezone).enrich(event)
    assert enriched is not None and {"youth", "new_year_eve"} <= set(enriched.genres)
    assert not enriched.lineup


def test_a_row_without_a_slug_gets_the_sites_night_page_and_its_own_venue_name() -> None:
    hangar = next(r for r in ROWS if r["id"].endswith("fd35"))
    event = parse_event(hangar, S, TZ)
    assert event is not None
    assert str(event.url) == "https://justloveit.co.il/events/night-6afee632dd07a58104f8fd35/"
    assert event.venue_name == "האנגר 17" and event.city == "תל אביב-יפו"
    assert event.title == "NEW YEAR’S EVE OF JUSTLOVEIT | האנגר 17"


def test_samples_hidden_rows_bare_zero_and_no_hour() -> None:
    assert parse_event(MINUS | {"is_sample": True}, S, TZ) is None
    assert parse_event(MINUS | {"status": "cancelled"}, S, TZ) is None
    assert parse_event(MINUS | {"doors_open_time": None, "time": None}, S, TZ) is None
    event = parse_event(MINUS | {"ticket_cost": 0}, S, TZ)
    assert event is not None and event.tickets == []


def test_a_changed_schema_without_a_date_is_no_event() -> None:
    assert parse_event({"id": "x", "name": "NIGHT", "time": "22:00"}, S, TZ) is None
