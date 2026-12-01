from datetime import date
from decimal import Decimal
from pathlib import Path

from partylinks.config import get_settings
from partylinks.enrichment import Enricher
from partylinks.models import ScrapedEvent
from partylinks.scrapers.mekirimaheret import (
    MekirimAheretSettings,
    page_urls,
    parse_page,
    price_tiers,
    retreat_dates,
)

FIXTURES = Path(__file__).parent / "fixtures" / "mekirimaheret"
SITE = "https://www.mekirimaheret.co.il"
TZ = "Asia/Jerusalem"
TODAY = date(2026, 12, 1)
S = MekirimAheretSettings.model_validate(get_settings().sources["mekirimaheret"])


def _start(event: ScrapedEvent) -> date:
    assert event.start_at is not None and event.start_at.utcoffset() is not None
    return event.start_at.date()


def _page(name: str) -> str:
    return (FIXTURES / f"{name}.html").read_text(encoding="utf-8")


def test_sitemap_pages_without_the_non_retreat_ones() -> None:
    urls = page_urls((FIXTURES / "pages-sitemap.xml").read_text(encoding="utf-8"), S)
    assert urls == [f"{SITE}/in-nature", f"{SITE}/zz-test-source", f"{SITE}/retreat-40-plus"]


def test_written_date_wins_over_the_stale_jsonld() -> None:
    # The page's JSON-LD still says 2026-10-15; its text says 25-27/02/27.
    (event,) = parse_page(_page("in-nature"), f"{SITE}/in-nature", S, TZ, today=TODAY)
    assert event.source == "mekirimaheret"
    assert event.source_event_id == "in-nature-2027-02-25"
    assert event.title == "ריטריט היכרויות לרווקים ורווקות — גילאי 27-42"
    assert _start(event) == date(2027, 2, 25)
    assert event.end_at is not None and event.end_at.date() == date(2027, 2, 28)  # the midnight after the last day
    assert event.time_known is False
    assert (event.venue_name, event.city) == ("ALAYA POLEG", "נתניה")
    assert (event.latitude, event.longitude) == (32.2698104, 34.8380682)
    assert event.extra["purchase_url"].startswith("https://payments.payplus.co.il/")
    assert event.extra["age_range"] == "27-42"
    assert event.images and event.images[0].startswith("https://static.wixstatic.com/")
    assert event.source_genres == ["singles", "retreat"]
    settings = get_settings()
    assert "singles_dating" in Enricher(settings.enrichment, settings.timezone)._detect_genres(event)


def test_year_less_date_and_open_price_round() -> None:
    (event,) = parse_page(_page("retreat-40-plus"), f"{SITE}/retreat-40-plus", S, TZ, today=TODAY)
    assert _start(event) == date(2026, 12, 17)
    assert event.end_at is not None and event.end_at.date() == date(2026, 12, 20)
    # The early rounds are SOLD OUT: the first open round ("הרשמה מוקדמת למאחרים") gives the rooms.
    assert [(t.name, t.price) for t in event.tickets] == [
        ("חדר משותף ל-3 אנשים (מיטת יחיד)", Decimal(2890)),
        ("חדר משותף ל-2 אנשים (מיטת יחיד)", Decimal(3090)),
        ("חדר משותף ל-2 אנשים (מיטת Queen)", Decimal(3290)),
        ("חדר פרטי", Decimal(3990)),
    ]
    assert (event.min_price, event.max_price) == (Decimal(2890), Decimal(3990))
    assert not any(t.is_free for t in event.tickets)


def test_reimbursement_and_discount_are_no_price() -> None:
    text = 'מחיר רגיל החזר של 1500 ש"ח הנחה של 200 ש"ח למשתתפים חוזרים'
    assert price_tiers(text, S) == ([], [])


def test_no_price_round_gives_no_price_not_free() -> None:
    page = _page("retreat-40-plus").replace("ש״ח", "").replace("שח", "")
    (event,) = parse_page(page, f"{SITE}/retreat-40-plus", S, TZ, today=TODAY)
    assert event.min_price is None and event.tickets == []


def test_dates_year_rollover_and_cross_month() -> None:
    assert retreat_dates("17-19/12", date(2027, 1, 10)) == [(date(2026, 12, 17), date(2026, 12, 19))]  # last one
    assert retreat_dates("17-19/12", date(2027, 6, 1)) == [(date(2027, 12, 17), date(2027, 12, 19))]
    assert retreat_dates("5-7/01", TODAY) == [(date(2027, 1, 5), date(2027, 1, 7))]
    assert retreat_dates("30/12-1/1/27", TODAY) == [(date(2026, 12, 30), date(2027, 1, 1))]
    # Ages, phone numbers and an impossible day are no dates.
    assert retreat_dates("גילאים 43-55 052-4313033 30-31/02/27", TODAY) == []


def test_page_without_a_retreat_is_empty() -> None:
    page = "<html><head><title>x</title></head><body>Submit Up</body></html>"
    assert parse_page(page, f"{SITE}/zz-test-source", S, TZ, today=TODAY) == []


def test_changed_schema_jsonld_date_is_the_fallback() -> None:
    # The written dates are gone (the heading renamed): the JSON-LD's date is used; a junk one is skipped.
    page = _page("retreat-40-plus").replace("הריטריטים הקרובים", "בקרוב")
    (event,) = parse_page(page, f"{SITE}/retreat-40-plus", S, TZ, today=TODAY)
    assert _start(event) == date(2026, 12, 17)
    junk = page.replace('"startDate":"2026-12-17"', '"startDate":17').replace(
        '"endDate":"2026-12-19"', '"endDate":null'
    )
    assert parse_page(junk, f"{SITE}/retreat-40-plus", S, TZ, today=TODAY) == []
