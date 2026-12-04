"""Ness Ziona's culture company (tarbut-nz.co.il): wp-json ``show`` rows (trimmed from the live site,
29.11.2026) and a performance's Smarticket page JSON-LD."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from partylinks.config import Settings
from partylinks.dedup import url_key
from partylinks.enrichment import Enricher
from partylinks.scrapers.tarbutnz import Hall, TarbutNzSettings, apply_box_office, parse_price, parse_show

TZ = "Asia/Jerusalem"
IL = ZoneInfo(TZ)
CFG = TarbutNzSettings(
    cron="0 0 * * *",
    halls={
        "היכל התרבות": Hall(
            venue_name="היכל התרבות נס ציונה", address="השריון 1, נס ציונה", latitude=31.9307476, longitude=34.7962655
        ),
        "בית הפנאי": Hall(
            venue_name="בית הפנאי נס ציונה", address="משה לוי 6, נס ציונה", latitude=31.9347449, longitude=34.7898605
        ),
    },
)
GENRES = {86: "בידור ומופעים", 85: "מופעי החודש", 67: "מוסיקה", 66: "תיאטרון", 71: "ריקודי עם"}


def _show(**acf: Any) -> dict[str, Any]:
    base = {
        "תת_כותרת": "",
        "מחיר_כרטיס": "80-190",
        "event_location": "בחירת מיקום:",
        "event_dates_list": [
            {
                "smart_id": "28041",
                "event_date": "20270215",
                "event_time": "18:00:00",
                "event_location": "בית הפנאי",
                "expired": False,
            },
            {
                "smart_id": "27911",
                "event_date": "20261124",
                "event_time": "18:30",
                "event_location": "בית הפנאי",
                "expired": True,
            },
            {
                "smart_id": "27983",
                "event_date": "20261229",
                "event_time": "18:30",
                "event_location": "בחירת מיקום:",
                "expired": False,
            },
        ],
    }
    return {
        "id": 442695,
        "link": "https://tarbut-nz.co.il/מופעים/tal-zilber/",
        "title": {"rendered": "ד״ר טל זילבר מארח את החלילנית הדר נויברג &#8211; מבאך ועד ברזיל"},
        "content": {"rendered": "<p>מסע מוזיקלי <strong>מקלאסיקה</strong> אל ברזיל</p>"},
        "genre": [86, 85, 67],
        "featured_media": "https://tarbut-nz.co.il/wp-content/uploads/2026/11/טל-זילבר.png",
        "acf": base | acf,
    }


def test_show_gives_one_event_per_current_performance() -> None:
    events = parse_show(_show(), GENRES, CFG, TZ)
    assert [e.source_event_id for e in events] == ["28041", "27983"]  # the expired date is left out
    first = events[0]
    assert first.title == "ד״ר טל זילבר מארח את החלילנית הדר נויברג – מבאך ועד ברזיל"
    assert first.start_at == datetime(2027, 2, 15, 18, 0, tzinfo=IL) and first.time_known
    assert first.venue_name == "בית הפנאי נס ציונה" and first.city == "נס ציונה"
    assert (first.latitude, first.longitude) == (31.9347449, 34.7898605)
    assert first.source_genres == ["מוסיקה"]  # the catch-all labels are no genre
    assert first.images == ["https://tarbut-nz.co.il/wp-content/uploads/2026/11/טל-זילבר.png"]
    assert (first.min_price, first.max_price) == (Decimal(80), Decimal(190))
    assert first.extra["purchase_url"] == "https://tarbut-nz.smarticket.co.il/event/28041"
    assert first.description and "מקלאסיקה" in first.description
    # The empty choice takes the hall the show's other dates name.
    assert events[1].venue_name == "בית הפנאי נס ציונה"
    enriched = Enricher(Settings().enrichment, TZ).enrich(first)
    assert enriched is not None and enriched.genres


def test_purchase_link_matches_the_smarticket_listing() -> None:
    """The smarticket source's url is "/<name>?id=<id>": dedup keys both the same way."""
    ours = parse_show(_show(), GENRES, CFG, TZ)[0].extra["purchase_url"]
    theirs = "https://tarbut-nz.smarticket.co.il/ד_ר_טל_זילבר?id=28041"
    assert url_key(ours) == url_key(theirs)


def test_price_range_and_zero() -> None:
    assert parse_price("80-190") == (Decimal(80), Decimal(190))
    assert parse_price("119-99") == (Decimal(99), Decimal(119))
    assert parse_price("149") == (Decimal(149), Decimal(149))
    assert parse_price("") == (None, None)
    # A bare 0 is no price, never free.
    zero = parse_show(_show(מחיר_כרטיס="0"), GENRES, CFG, TZ)[0]
    assert zero.min_price is None and zero.max_price is None
    free = parse_show(_show(מחיר_כרטיס="כניסה חופשית"), GENRES, CFG, TZ)[0]
    assert free.min_price == Decimal(0)


def test_box_office_page_adds_end_sold_out_and_hall() -> None:
    event = parse_show(_show(event_location="בחירת מיקום:", event_dates_list=[
        {"smart_id": "27397", "event_date": "20261222", "event_time": "20:30:00",
         "event_location": "בחירת מיקום:", "expired": False},
    ], מחיר_כרטיס=""), GENRES, CFG, TZ)[0]  # fmt: skip
    assert event.latitude is None
    page = """<script type="application/ld+json">{"@context": "https://schema.org", "@type": "Event",
    "name": "x", "startDate": "2026-12-22T20:30:00", "endDate": "2026-12-22T22:00:00",
    "location": {"@type": "Place", "name": "היכל התרבות . רח' השריון 1 נס ציונה", "streetAddress": "השיריון 1"},
    "offers": {"@type": "Offer", "price": "80", "availability": "https://schema.org/SoldOut"}}</script>"""
    done = apply_box_office(event, page, CFG, TZ)
    assert done.end_at == datetime(2026, 12, 22, 22, 0, tzinfo=IL)
    assert done.is_sold_out
    assert done.min_price == Decimal(80)
    assert done.venue_name == "היכל התרבות נס ציונה" and done.latitude == 31.9307476


def test_box_office_zero_price_is_no_price() -> None:
    event = parse_show(_show(מחיר_כרטיס=""), GENRES, CFG, TZ)[0]
    page = """<script type="application/ld+json">{"@type": "Event", "offers": {"price": "0"}}</script>"""
    assert apply_box_office(event, page, CFG, TZ).min_price is None


def test_show_without_title_or_dates() -> None:
    assert parse_show({"id": 1, "link": "https://x", "title": {"rendered": ""}, "acf": {}}, GENRES, CFG, TZ) == []
    assert parse_show(_show(event_dates_list=[]), GENRES, CFG, TZ) == []


def test_the_posts_own_excerpt_leads_the_text() -> None:
    """The lead lines the show page puts under its title come from the post's excerpt, not its content: "דרמה
    מפתיעה." (השותפה) and "מופע סטנד אפ" (Eli Yatzpan, a stand-up show, not only a show) were lost (4.12.2026)."""
    roommate = _show() | {
        "title": {"rendered": "השותפה | הקאמרי"},
        "content": {"rendered": "<p>מאת <strong>ג'ן סילברמן</strong></p>\n<p>דואט מצחיק, שנון ונוגע ללב שכבש את הקהל בברודווי.</p>\n"},
        "excerpt": {"rendered": "<p>דרמה מפתיעה.<br />\nדואט מצחיק, שנון ונוגע ללב שכבש את הקהל בברודווי.</p>\n"},
    }  # fmt: skip
    text = parse_show(roommate, GENRES, CFG, TZ)[0].description
    assert text == "דרמה מפתיעה.\n\nמאת ג'ן סילברמן\n\nדואט מצחיק, שנון ונוגע ללב שכבש את הקהל בברודווי."

    yatzpan = _show() | {
        "title": {"rendered": "אלי יצפאן &#8211; מופע חדש"},
        "genre": [86],
        "content": {"rendered": "<p>אלי יצפאן האיש שמצחיק מדינה שלמה חוזר לבמה במופע בידור חדש.</p>"},
        "excerpt": {"rendered": "<p>מופע סטנד אפ</p>\n"},
    }
    event = parse_show(yatzpan, GENRES, CFG, TZ)[0]
    assert (event.description or "").startswith("מופע סטנד אפ\n\n")
    assert Enricher(Settings().enrichment, TZ)._detect_genres(event) == ["stand_up"]

    # WordPress's own excerpt, the text's start cut with "[…]", is not repeated.
    auto = _show() | {"excerpt": {"rendered": "<p>מסע מוזיקלי מקלאסיקה אל [&hellip;]</p>\n"}}
    assert parse_show(auto, GENRES, CFG, TZ)[0].description == "מסע מוזיקלי מקלאסיקה אל ברזיל"
