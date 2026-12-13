"""Technoda (tickets.technoda.org.il): the box office's packages, sessions and prices, and the museum page's text.

Fixtures (13.12.2026), the app's own JSON answers: the packages (the two Medicine Museum routes), each route's
sessions (18.12 and 25.12; "לגעת בלב" 10:00, "המוח הגמיש" 12:00, 90 minutes), the prices of one session (₪35-70),
and the museum page on the main site cut to its tours block.
"""

from __future__ import annotations

import json
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

from partylinks.config import Settings
from partylinks.enrichment import Enricher
from partylinks.scrapers.technoda import TechnodaSettings, info_texts, package_name, parse_session

TZ = "Asia/Jerusalem"
IL = ZoneInfo(TZ)
FIXTURES = Path(__file__).parent / "fixtures" / "technoda"
CFG = TechnodaSettings.model_validate(
    {
        "cron": "0 0 * * *",
        "venue_name": "טכנודע - המוזיאון הישראלי לרפואה ומדע",
        "address": "הרב ניסים 2, חדרה",
        "city": "חדרה",
        "latitude": 32.4384467,
        "longitude": 34.88862,
    }
)


def _json(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text("utf-8"))


def _packages() -> dict[int, dict]:
    return {int(p["PackageId"]): p for p in _json("packages.json")["packages"]}


def _texts() -> dict[str, str]:
    html = (FIXTURES / "medicine_museum.html").read_text("utf-8")
    return info_texts(html, CFG.info_start, [package_name(p["packageName"]) for p in _packages().values()])


def test_route_paragraphs_from_the_museum_page() -> None:
    texts = _texts()
    assert texts[""].startswith("סיור מודרך בקבוצות קטנות")
    assert texts["לגעת בלב"].startswith("מסלול שעובר בשלוש תערוכות, הלב")
    assert texts["המוח הגמיש"].startswith("מסלול שעובר בשלוש תערוכות, המוח")


def test_session_with_its_own_prices() -> None:
    package = _packages()[24]
    row = next(r for r in _json("events_24.json")["events"] if r["eventId"] == 4495)
    event = parse_session(package, row, _json("prices_24_4495.json")["prices"], _texts(), CFG, TZ)
    assert event is not None and event.source == "technoda" and event.source_event_id == "4495"
    assert event.title == "סיור במוזיאון הרפואה: המוח הגמיש"
    assert event.start_at == datetime(2026, 12, 18, 12, 0, tzinfo=IL)
    assert event.end_at == datetime(2026, 12, 18, 13, 30, tzinfo=IL)
    assert (event.min_price, event.max_price) == (Decimal(35), Decimal(70))
    assert {t.name for t in event.tickets} >= {"מבוגר", "ילד 3-8"} and not any(t.is_free for t in event.tickets)
    assert not event.is_sold_out and event.extra["seats_left"] == 30
    assert str(event.url) == event.extra["purchase_url"]
    assert str(event.url).startswith("https://tickets.technoda.org.il/?pkg=24&") and "ev=4495" in str(event.url)
    assert event.images == ["https://tickets.technoda.org.il/api/img/brainH.png"]
    assert (event.venue_name, event.city, event.latitude) == (CFG.venue_name, "חדרה", 32.4384467)
    assert (event.description or "").startswith("סיור מודרך") and "המוח, הגנטיקה" in (event.description or "")
    assert "חנוכה" not in (event.description or "")  # the package's sales blurb is not this session's
    enriched = Enricher(Settings().enrichment, TZ).enrich(event)
    assert enriched is not None and {"tours", "museums"} <= set(enriched.genres)
    assert "hanukkah" not in enriched.genres


def test_zero_price_is_no_price_and_closed_session_is_sold_out() -> None:
    package = _packages()[23]
    row = dict(_json("events_23.json")["events"][0], closeForSale=1)
    prices = [{"PriceId": 1, "Price": "0.0", "VisitorDescriptionHE": "מבוגר"}]
    event = parse_session(package, row, prices, {}, CFG, TZ)
    assert event is not None and event.min_price is None and event.is_sold_out
    assert event.tickets[0].price is None and not event.tickets[0].is_free


def test_undated_session_and_name_tidy() -> None:
    package = _packages()[23]
    assert parse_session(package, {"eventId": 1, "eventDate": "", "eventTime": "10:00"}, [], {}, CFG, TZ) is None
    assert package_name("חנוכה  2026- טכנושף") == "חנוכה 2026 – טכנושף"
