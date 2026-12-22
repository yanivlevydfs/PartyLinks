"""Eventati: the Hebrew events page of the new site (he_events.html, 22.12.2026), and the Wix Events page helpers the
old site used and other Wix sources still use: the events widget, the event sitemap and one Hebrew event page, trimmed
real answers (27.11.2026)."""

from __future__ import annotations

from pathlib import Path

from partylinks.config import Settings
from partylinks.enrichment import Enricher
from partylinks.event_text import description_layout
from partylinks.models import ScrapedEvent
from partylinks.scrapers.eventati import (
    EventatiSettings,
    list_slugs,
    parse_cards,
    parse_event,
    rich_text,
    sitemap_slugs,
)

FIXTURES = Path(__file__).parent / "fixtures" / "eventati"
TZ = "Asia/Jerusalem"
URL = "https://www.eventati.org/he/event-details/anhyar"


def _read(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def test_list_slugs() -> None:
    slugs = list_slugs(_read("allevents.html"))
    assert len(slugs) == 10 and "anhyar" in slugs and "wynk-ya-baba-nawyl" in slugs


def test_sitemap_keeps_recent_pages_only() -> None:
    slugs = sitemap_slugs(_read("sitemap.xml"), "2026-01-01")
    assert "anhyar" in slugs and "mhmd-n-mt-fy-sfya-2" in slugs  # an upcoming show the widget does not list
    assert "wd-tnws" not in slugs  # changed 16.12.2025: a past event


def test_event_page() -> None:
    event = parse_event(_read("event.html"), URL, TZ)
    assert event is not None
    assert event.title == "קריסה"
    assert event.start_at is not None and event.start_at.isoformat() == "2026-12-14T19:00:00+02:00"
    assert event.end_at is None  # the site hides its end
    assert event.venue_name == "תיאטרון אלחנין" and event.city == "נצרת" and event.address == "נצרת"  # the pin's town
    assert event.latitude == 32.6898301 and event.longitude == 35.2981048
    assert [(t.name, t.price) for t in event.tickets] == [("כרטיס יחיד", 30)]
    assert event.min_price == 30 and event.extra["purchase_url"] == URL
    assert event.images and event.images[0].startswith("https://static.wixstatic.com/media/")


def test_cancelled_and_undated_pages_are_skipped() -> None:
    page = _read("event.html")
    assert parse_event(page.replace('"status": 0', '"status": 3'), URL, TZ) is None
    assert parse_event(page.replace('"scheduleTbd": false', '"scheduleTbd": true'), URL, TZ) is None
    assert parse_event("<html>Checking Your Request</html>", URL, TZ) is None


def test_enrichment_places_it_in_nazareth() -> None:
    event = parse_event(_read("event.html"), URL, TZ)
    assert event is not None
    enriched = Enricher(Settings().enrichment, TZ).enrich(event)
    assert enriched is not None and enriched.city == "נצרת" and enriched.genres


def test_event_page_gives_its_summary_and_its_details_text() -> None:
    """ليلة أنس (/he/event-details/lylt-ans-2, 4.12.2026): the summary was stored; the page's "פרטי האירוע" (the
    Wix event's longDescription: the evening, the hosts, its date, place and free entry lines) was lost."""
    e = parse_event(_read("event_lylt_ans.html"), "https://www.eventati.org/he/event-details/lylt-ans-2", TZ)
    assert e is not None and e.description is not None
    assert e.description.startswith("أمسية غنائية مميزة مع فرقة سراج")  # the summary
    assert "\n\n🎶 **ليلة أُنس مع فرقة سراج** 🎶\n\n" in e.description
    assert "📅 الخميس، 17.12.2026\n🕖 الساعة 19:00\n📍 المركز الجماهيري – مجد الكروم\n🎟️ الدخول مجاني" in e.description
    assert e.description.endswith("كونوا على الموعد لنعيش معًا ليلة من الأنس والطرب واللحظات الجميلة")
    layout = description_layout(e.description, Settings().event_text)
    assert layout is not None and [b.kind for b in layout.blocks] == ["p", "p", "p", "p", "ul", "p"]
    enriched = Enricher(Settings().enrichment, TZ).enrich(e)
    assert enriched is not None and enriched.genres == ["culture"]


def test_rich_text_lists_headings_and_no_pictures() -> None:
    def text(words: str) -> dict[str, object]:
        return {"type": "TEXT", "textData": {"text": words}}

    doc = {
        "nodes": [
            {"type": "HEADING", "nodes": [text("התוכנית")]},
            {"type": "BULLETED_LIST", "nodes": [{"type": "LIST_ITEM", "nodes": [{"type": "PARAGRAPH", "nodes": [text("א")]}]},
                                                {"type": "LIST_ITEM", "nodes": [{"type": "PARAGRAPH", "nodes": [text("ב")]}]}]},
            {"type": "IMAGE", "nodes": [], "imageData": {"altText": "poster"}},
            {"type": "PARAGRAPH", "nodes": []},
            {"type": "PARAGRAPH", "nodes": [text("סוף "), text("הערב")]},
        ]
    }  # fmt: skip
    assert rich_text(doc) == "**התוכנית**\n• א\n• ב\n\nסוף הערב"
    assert rich_text(None) is None and rich_text({"nodes": []}) is None


def _cards() -> dict[str, ScrapedEvent]:
    return {
        str(e.source_event_id): e
        for e in parse_cards(_read("he_events.html"), EventatiSettings(cron="8 9,21 * * *"), TZ)
    }


def test_new_site_cards_are_the_events() -> None:
    """22.12.2026: /allevents and /he/event-details/ answer 404; the cards of /he/events are every upcoming event."""
    events = _cards()
    assert len(events) == 7  # 9 cards: "מעדתש אעידהא" and the Haifa disco have no date yet
    e = events["ghnwa-m-byat-2"]
    assert e.title == "שרים עם ביאת (2)" and e.venue_name == "תיאטרון בוקעאתא" and e.city == "בוקעאתא"
    assert e.start_at is not None and e.start_at.isoformat() == "2026-12-21T19:00:00+02:00"
    assert e.min_price == 0 and e.has_free_entry and not e.is_sold_out and e.source_genres == ["מוזיקה"]
    assert str(e.url) == "https://www.eventati.org/he/events-details?slug=ghnwa-m-byat-2"
    assert e.images and e.images[0].startswith("https://static.wixstatic.com/media/")


def test_new_site_towns_and_prices() -> None:
    events = _cards()
    umm = events["mhmd-n-mt-fy-am-alfhm"]
    assert umm.city == "אום אל-פחם" and umm.min_price == 90 and umm.country is None
    assert umm.start_at is not None and umm.start_at.isoformat() == "2027-01-21T20:00:00+02:00"
    amman = events["new-years-eve"]  # the W Amman: abroad, in Jordan's time
    assert amman.country == "JO" and amman.city == "עמאן" and amman.min_price == 350
    assert amman.start_at is not None and amman.start_at.isoformat() == "2026-12-31T20:00:00+03:00"
