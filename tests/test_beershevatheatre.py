"""Be'er Sheva Theatre: performance links and iframe-page JSON-LD to ScrapedEvent."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from partylinks.config import Settings
from partylinks.enrichment import Enricher
from partylinks.event_text import description_layout
from partylinks.models import TierStatus
from partylinks.scrapers.beershevatheatre import parse_performance, performance_ids, show_pages, show_text

PAGE = (Path(__file__).parent / "fixtures/beershevatheatre/event_9324.html").read_text("utf-8")
BASE = "https://b7t.smarticket.co.il"


def test_links_from_both_url_shapes() -> None:
    html = f'<a href="{BASE}//iframe/event/9324">x</a> <a href="{BASE}/event/9176">y</a> <a href="{BASE}/event/9324">'
    assert performance_ids(html) == ["9324", "9176"]


def test_sold_out_performance() -> None:
    e = parse_performance(PAGE, "9324", BASE, "Asia/Jerusalem")
    assert e is not None and e.title == "מישהו לרוץ איתו" and e.url.unicode_string() == f"{BASE}/event/9324"
    assert e.start_at is not None
    assert e.start_at.isoformat() == "2026-10-26T20:30:00+02:00" and e.end_at is not None
    assert e.address == "שדרות יצחק רגר 41, באר שבע" and e.extra["hall"] == "אולם 1"
    assert e.min_price == Decimal(90) and e.is_sold_out and e.tickets[0].status is TierStatus.SOLD_OUT
    assert e.event_types == ["theatre", "תיאטרון בחירה"]
    assert e.images and "//uploads" not in e.images[0].split("://", 1)[1]


def test_each_performance_links_its_show_page() -> None:
    html = (
        '<a href="https://b7t.co.il/shows/%d7%94%d7%a9%d7%95%d7%aa%d7%a4%d7%94-2/?event_link='
        f'{BASE}//event/9352" class="buy-tickets">לרכישת כרטיסים</a>'
        f'<a href="https://b7t.co.il/shows/x/?event_link={BASE}//iframe/event/9214">x</a>'
    )
    assert show_pages(html) == {"9352": "https://b7t.co.il/shows/השותפה-2/", "9214": "https://b7t.co.il/shows/x/"}


def test_show_page_gives_the_whole_text() -> None:
    """השותפה (/shows/השותפה-2/, 4.12.2026): the iframe page has no description; the show page has the subtitle,
    the guest theatre, the synopsis, the creators and the cast. No performance had a description."""
    text = show_text((Path(__file__).parent / "fixtures/beershevatheatre/show_hashutafa.html").read_text("utf-8"))
    assert text is not None
    assert text.startswith("דרמה מפתיעה\nתיאטרון הקאמרי\n\nשרון היא פנסיונרית גרושה")
    assert "דואט מצחיק, שנון ונוגע ללב שכבש את הקהל בברודווי." in text
    assert "**יוצרים**\nמאת ג'ן סילברמן\nתרגום גור קורן\nבימוי שירילי דשא\nתפאורה אלכסנדרה נרדי" in text
    assert text.endswith("**משתתפים**\nמיקי קם, אודיה קורן")
    # Not the page's title, buttons, trailer, ticket list or cookie notice.
    for noise in ("לרכישת כרטיסים", "טריילר", "רכישת כרטיסים", "אולם 1 25-01-2027", "cookies"):
        assert noise not in text
    settings = Settings()
    layout = description_layout(text, settings.event_text)
    assert layout is not None and [b.kind for b in layout.blocks][-4:] == ["h", "p", "h", "p"]
    event = parse_performance(PAGE, "9324", BASE, "Asia/Jerusalem")
    assert event is not None
    event.description = text
    enriched = Enricher(settings.enrichment, "Asia/Jerusalem").enrich(event)
    assert enriched is not None and enriched.genres == ["theatre"]
