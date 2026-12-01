from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path

from partylinks.config import get_settings
from partylinks.enrichment import Enricher
from partylinks.scrapers import source_settings
from partylinks.scrapers.pioneers import (
    PioneersSettings,
    canonical,
    event_links,
    occurrences,
    parse_page,
    price_tiers,
)

FIXTURES = Path(__file__).parent / "fixtures" / "pioneers"
TZ = "Asia/Jerusalem"
TODAY = date(2026, 12, 1)
SITEMAP = """<?xml version="1.0" encoding="UTF-8"?><urlset>
<url><loc>https://pioneers.co.il/events/</loc><lastmod>2026-11-30T15:58:45+00:00</lastmod></url>
<url><loc>https://pioneers.co.il/events/%d7%97%d7%a0%d7%95%d7%9b%d7%94-%d7%91%d7%9e%d7%95%d7%96%d7%99%d7%90%d7%95%d7%9f/</loc></url>
<url><loc>https://pioneers.co.il/events/4219/</loc></url>
</urlset>"""


def _settings() -> PioneersSettings:
    return PioneersSettings(
        cron="27 9,21 * * *",
        venue_name="מוזיאון העמק",
        address="קיבוץ יפעת",
        city="יפעת",
        latitude=32.6771965,
        longitude=35.2238731,
        labels={"משפוחה": ["לכל המשפחה"], "סרט ושיח": ["קולנוע"]},
    )


def _page(name: str, url: str = "https://pioneers.co.il/events/x/") -> list:
    return parse_page((FIXTURES / name).read_text(encoding="utf-8"), url, _settings(), TZ, TODAY)


def test_one_dated_concert_page() -> None:
    [event] = _page("shirim_yotzrim.html")
    assert event.source_event_id == "4207"
    assert event.title == '"שרים יוצרים" - שרים אהוד מנור'
    assert event.start_at.isoformat() == "2026-12-03T11:00:00+02:00"  # "יום חמישי 3.12": the year from the post
    assert event.end_at is not None and event.end_at.time() == time(12, 30)
    assert event.time_known
    assert (event.venue_name, event.city, event.latitude) == ("מוזיאון העמק", "יפעת", 32.6771965)
    assert event.min_price == event.max_price == Decimal(50)
    assert event.extra["purchase_url"] == "https://tickchak.co.il/114915"
    assert event.images and event.images[0].startswith("https://pioneers.co.il/wp-content/uploads/")
    assert event.description and "אהוד מנור" in event.description
    assert not event.is_sold_out


def test_two_days_on_one_page_are_two_events_with_their_own_hours() -> None:
    first, second = _page("vintage_fair.html")  # "יום שישי 15.5 | יום שבת 16.5", "בשישי 9-14 | בשבת 9-15"
    assert first.source_event_id == "3965-20260515" and second.source_event_id == "3965-20260516"
    assert first.end_at is not None and first.end_at.hour == 14
    assert second.end_at is not None and second.end_at.hour == 15
    assert [t.is_free for t in first.tickets] == [True] and first.min_price == Decimal(0)  # "הכניסה חופשית"


def test_a_range_is_one_event_from_first_to_last_day() -> None:
    [event] = _page("hanukkah.html")  # "5-11.12.26", "9:00 - 15:00 | שבת 10:00- 14:00 | ..."
    assert event.start_at.isoformat() == "2026-12-05T09:00:00+02:00"
    assert event.end_at is not None and event.end_at.isoformat() == "2026-12-11T15:00:00+02:00"
    assert "purchase_url" not in event.extra  # no button on the page


def test_free_day_has_a_free_tier() -> None:
    [event] = _page("free_day.html")
    assert event.start_at.date() == date(2026, 12, 11)
    assert event.tickets[0].is_free and event.min_price == Decimal(0)


def test_registration_form_is_the_link() -> None:
    [event] = _page("dnd_camp.html")  # "א'-ה' בתאריכים 6-10.12.26"
    assert (event.start_at.date(), event.end_at and event.end_at.date()) == (date(2026, 12, 6), date(2026, 12, 10))
    assert event.extra["purchase_url"].startswith("https://docs.google.com/forms/")
    assert event.min_price == Decimal(850)


def test_course_series_and_undated_posts_are_skipped() -> None:
    assert _page("course_series.html") == []  # "| ימי שלישי | 6.10 | 13.10 | 20.10"
    assert _page("recruitment.html") == []  # no date at all


def test_sold_out_page() -> None:
    [event] = _page("sold_out.html")
    assert event.is_sold_out
    assert event.start_at.isoformat() == "2026-10-23T12:30:00+03:00"  # doors 12:00, the show 12:30
    assert (event.min_price, event.max_price) == (Decimal(80), Decimal(120))


def test_a_bare_zero_or_no_amount_is_no_price() -> None:
    assert price_tiers("כמפורט מעלה") == []
    assert price_tiers('0 ש"ח') == []
    assert [t.price for t in price_tiers('30 ש"ח מגיל 2 | 50% הנחה כמפורט במחירון')] == [Decimal(30)]
    tiers = price_tiers("ללא עלות | בהרשמה מראש")
    assert len(tiers) == 1 and tiers[0].is_free


def test_date_shapes() -> None:
    s = _settings()
    anchor = date(2026, 9, 28)

    def days(text: str, clock: str = "") -> list[tuple[str, str | None]]:
        return [
            (o.start.isoformat(), o.end.isoformat() if o.end else None) for o in occurrences(text, clock, anchor, s, TZ)
        ]

    assert days("שבת 26.9 עד שבת 3.10", "9:00 - 15:00") == [("2026-09-26T09:00:00+03:00", "2026-10-03T15:00:00+03:00")]
    assert days("09/09/2026", "20:30") == [("2026-09-09T20:30:00+03:00", None)]
    assert days("יום ה' 18.6") == [("2027-06-18T00:00:00+03:00", None)]  # long before the post: next year
    assert days("יום שבת 6.6.", "10:00 פתיחת שערים | 10:30 לומדים")[0][0] == "2027-06-06T10:30:00+03:00"
    assert days("1-21.7.2026", "8:30 - 13:30") == [("2026-07-01T08:30:00+03:00", "2026-07-21T13:30:00+03:00")]
    assert days("ימי שלישי פעם בשבועיים | 3.11, 17.11, 1.12") == []
    assert days("לפי הזמנה") == [] and days("ראשון - חמישי") == []
    [undated] = occurrences("יום שני 7.12", "", anchor, s, TZ)
    assert not undated.time_known


def test_event_links_from_listing_and_sitemap() -> None:
    s = _settings()
    home = event_links((FIXTURES / "home_links.html").read_text(encoding="utf-8"), s)
    assert len(set(home)) == 6 and all(u.startswith("https://pioneers.co.il/events/") for u in home)
    from_sitemap = event_links(SITEMAP, s)
    assert from_sitemap == ["https://pioneers.co.il/events/חנוכה-במוזיאון/", "https://pioneers.co.il/events/4219/"]
    assert canonical("https://pioneers.co.il/events/4219") == canonical("https://pioneers.co.il/events/4219/")
    assert set(from_sitemap) <= set(home)


def test_enrichment_gives_site_genres() -> None:
    settings = get_settings()
    enricher = Enricher(settings.enrichment, settings.timezone)
    configured = source_settings("pioneers", settings)
    assert isinstance(configured, PioneersSettings)
    for name in ("shirim_yotzrim.html", "hanukkah.html", "free_day.html"):
        html = (FIXTURES / name).read_text(encoding="utf-8")
        for event in parse_page(html, "https://pioneers.co.il/events/x/", configured, TZ, TODAY):
            enriched = enricher.enrich(event)
            assert enriched is not None and enriched.genres, event.title


def test_dates_are_aware_in_israel() -> None:
    [event] = _page("shirim_yotzrim.html")
    assert isinstance(event.start_at, datetime) and event.start_at.utcoffset() is not None
