"""Paykal (OneCity WooCommerce shops): Store API rows, the FooEvents tab and the event / non-event rules."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

from partylinks.config import get_settings
from partylinks.enrichment import Enricher
from partylinks.scrapers.paykal import (
    EventTab,
    PaykalSettings,
    PaykalShop,
    _city,
    build_event,
    candidate,
    parse_hidden_page,
    parse_sitemap,
    parse_store_row,
    parse_tab,
    shop_key,
    text_dates,
)

TZ = "Asia/Jerusalem"
TODAY = date(2026, 11, 29)
GANRAVE = PaykalShop(url="https://www.paykal.co.il/ganrave", name="מועצה אזורית גן רווה", city="מועצה אזורית גן רווה", regional=True)  # fmt: skip
OMER = PaykalShop(url="https://www.paykal.co.il/omer", name="מועצה מקומית עומר", city="עומר")
SETTINGS = PaykalSettings(tenants=[GANRAVE, OMER], cron="0 0 * * *")


def _prices(price: str, minor: int = 2) -> dict:
    return {"price": price, "regular_price": price, "sale_price": price, "price_range": None,
            "currency_code": "ILS", "currency_minor_unit": minor}  # fmt: skip


# The Store API row of "הענק וגנו" (ganrave 110337, Nov 2026), its description shortened.
GIANT = {
    "id": 110337,
    "name": "הצגה &quot;הענק וגנו&quot;",
    "permalink": "https://www.paykal.co.il/ganrave/product/the-giant-and-his-garden/",
    "description": "<p><strong>הספרייה האזורית גן-רווה מזמינה את הילדים</strong></p>\n"
    "<p><strong>יום רביעי </strong><strong><u>16.12.26</u></strong> <strong> שעה</strong> <u>17:00</u></p>\n"
    "<p><strong>עלות כרטיס: 15 ₪ לילד</strong></p>",
    "short_description": "",
    "prices": _prices("1500"),
    "images": [{"id": 1, "src": "https://www.paykal.co.il/ganrave/wp-content/uploads/sites/141/2026/11/giant.jpeg"}],
    "categories": [{"id": 247, "name": "אירועים", "slug": "events"}],
    "tags": [],
    "is_in_stock": True,
}

# The FooEvents tab of that page, as served.
GIANT_TAB = """<div class="woocommerce-Tabs-panel" id="tab-woocommerce_events" role="tabpanel">
<h2>פרטי האירוע</h2>
<p><b>תאריך: </b>16/12/2026</p>
<p><b>שעת התחלה: </b> 17:00  <span class="fooevents-tab-timezone" title=""></span></p>
<p><b>מיקום: </b> אודיטוריום בניין הספרייה במועצה</p>
</div>"""

# The free Hanukkah happening (ganrave 110567): price 0, an empty FooEvents tab, date and place in the text.
HANUKA = {
    "id": 110567,
    "name": "הפנינג חנוכה למשפחות הקבע והמילואים",
    "permalink": "https://www.paykal.co.il/ganrave/product/hanuca/",
    "description": "<p>מתי ? 08/12/2026&nbsp; &nbsp;בין השעות&nbsp; 15:00-18:00</p>\n"
    "<p>איפה ? בית התרבות והאומנות , גבעת ברנר</p>\n<p>ללא עלות, רישום מראש בלינק המצ&quot;ב</p>",
    "prices": _prices("0"),
    "images": [],
    "categories": [{"id": 247, "name": "אירועים", "slug": "events"}],
}


def _row(**kw: object) -> dict:
    return {**GIANT, "id": 1, "description": "", **kw}


def test_store_row_and_tab_give_the_event() -> None:
    product = parse_store_row(GIANT, GANRAVE)
    assert product and product.name == 'הצגה "הענק וגנו"' and product.price == Decimal(15)
    tab = parse_tab(GIANT_TAB)
    assert tab == EventTab(day=date(2026, 12, 16), start=time(17, 0), end=None, place="אודיטוריום בניין הספרייה במועצה")
    event = build_event(product, tab, TZ)
    assert event is not None
    assert event.source_event_id == "ganrave:110337"
    assert event.start_at and event.start_at.isoformat() == "2026-12-16T17:00:00+02:00" and event.time_known
    assert event.end_at is None
    assert event.venue_name == "אודיטוריום בניין הספרייה במועצה"
    assert event.city == "מועצה אזורית גן רווה"  # the place names no locality
    assert event.organizer == "מועצה אזורית גן רווה"
    assert [t.price for t in event.tickets] == [Decimal(15)] and not event.tickets[0].is_free
    assert event.extra["purchase_url"] == str(event.url)
    assert event.image_url and event.image_url.endswith("giant.jpeg")
    assert event.source_genres == ["אירועים"]
    settings = get_settings()
    enriched = Enricher(settings.enrichment, settings.timezone).enrich(event)
    assert enriched is not None and enriched.genres


def test_text_date_hours_place_and_free() -> None:
    product = parse_store_row(HANUKA, GANRAVE)
    assert product and candidate(product, SETTINGS, TODAY)
    event = build_event(product, parse_tab("<div id='tab-woocommerce_events'><h2>פרטי האירוע</h2></div>"), TZ)
    assert event and event.start_at and event.end_at
    assert (event.start_at.hour, event.end_at.hour) == (15, 18)
    assert event.venue_name == "בית התרבות והאומנות"
    assert event.city == "גבעת ברנר"  # a regional council: the locality its place names
    assert [(t.price, t.is_free) for t in event.tickets] == [(Decimal(0), True)]  # the text says "ללא עלות"


def test_a_zero_price_alone_is_no_price() -> None:
    product = parse_store_row(_row(prices=_prices("0"), description="<p>הרצאה ביום 14.12.26 בשעה 20:00</p>"), GANRAVE)
    assert product and product.price == 0
    event = build_event(product, EventTab(), TZ)
    assert event and event.tickets == []


def test_variable_price_range() -> None:
    row = _row(prices={**_prices("0"), "price_range": {"min_amount": "4000", "max_amount": "8000"}})
    product = parse_store_row(row, OMER)
    event = (
        build_event(product, EventTab(day=date(2026, 12, 9), start=time(19), end=time(21, 30)), TZ) if product else None
    )
    assert event and [t.price for t in event.tickets] == [Decimal(40), Decimal(80)]
    assert event.end_at and event.end_at.hour == 21 and event.city == "עומר"


def test_non_events_are_no_candidates() -> None:
    def cand(**kw: object) -> bool:
        product = parse_store_row(_row(**kw), GANRAVE)
        return bool(product and candidate(product, SETTINGS, TODAY))

    assert cand(description="<p>16.12.26 בשעה 17:00</p>")
    # a tender, a fee, a subscription: by name or by category
    assert not cand(name="מכרז מסגרת פומבי מס' 47/2026", description="<p>מועד אחרון 6.12.2026</p>")
    assert not cand(name="תשלום אגרת נישואין")
    assert not cand(name="מנוי עונתי לפארק")
    assert not cand(categories=[{"name": "מכרזים", "slug": "bids"}], description="<p>6.12.2026</p>")
    # a series: several dates (outside an event category; in one, only a FooEvents date makes it an event)
    series = "<p>ימי שני 07/12/26, 14/12/26, 21/12/26</p>"
    assert not cand(description=series, categories=[{"name": "קורסים", "slug": "courses"}])
    product = parse_store_row(_row(description=series), GANRAVE)
    assert product and candidate(product, SETTINGS, TODAY) and build_event(product, EventTab(), TZ) is None
    # a past date; a closed audience
    assert not cand(description="<p>17.11.2026</p>")
    assert not cand(description="<p>משפחות שכולות יקרות, 16.12.2026</p>")
    # an undated product outside an event category
    assert not cand(categories=[{"name": "מוצרים ושירותים", "slug": "products"}])


def test_undated_event_product_needs_a_recent_edit() -> None:
    product = parse_store_row(_row(), GANRAVE)
    assert product and candidate(product, SETTINGS, TODAY)  # no lastmod known: read its page
    product.lastmod = datetime.now(UTC) - timedelta(days=400)
    assert not candidate(product, SETTINGS, TODAY)
    product.lastmod = datetime.now(UTC) - timedelta(days=5)
    assert candidate(product, SETTINGS, TODAY)
    assert build_event(product, EventTab(), TZ) is None  # and no date on its page: no event


def test_text_dates() -> None:
    assert text_dates("ביום רביעי 19.5.27 בשעה 17:00") == [date(2027, 5, 19)]
    assert text_dates("08/12/2026 ושוב 8.12.26") == [date(2026, 12, 8)]
    assert text_dates("מס' 47/2026, 31/02/2026") == []


def test_sitemap_and_shop_key() -> None:
    xml = """<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
    <url><loc>https://www.paykal.co.il/br7/product/singing-in-white/</loc><lastmod>2026-05-25T14:18:20+00:00</lastmod></url>
    <url><loc>https://www.paykal.co.il/br7/shop/</loc></url></urlset>"""
    assert parse_sitemap(xml) == [
        ("https://www.paykal.co.il/br7/product/singing-in-white/", datetime(2026, 5, 25, 14, 18, 20, tzinfo=UTC)),
        ("https://www.paykal.co.il/br7/shop/", None),
    ]
    assert parse_sitemap("<html>") == []
    assert shop_key("https://www.paykal.co.il/ganrave/product/x/") == "ganrave"
    assert shop_key("https://netanya.paykal.co.il") == "netanya"


def test_hidden_page() -> None:
    page = """<html><head><meta property="og:image" content="https://www.paykal.co.il/br7/wp-content/uploads/a.jpg"></head>
    <body class="product-template-default postid-106349"><h1 class="product_title">ריט ריט נשי</h1>
    <p class="price"><span class="woocommerce-Price-amount amount"><bdi>100.00&nbsp;<span>₪</span></bdi></span></p>
    <div id="tab-description"><h2>תיאור</h2><p>ריט ריט נשי 13.12.26 בשעה 18:00</p></div></body></html>"""
    shop = PaykalShop(url="https://www.paykal.co.il/br7", name="עיריית באר שבע", city="באר שבע")
    product = parse_hidden_page(page, "https://www.paykal.co.il/br7/product/retreat/", shop, None)
    assert product and product.id == "106349" and product.name == "ריט ריט נשי" and product.price == Decimal(100)
    assert product.image == "https://www.paykal.co.il/br7/wp-content/uploads/a.jpg"
    event = build_event(product, parse_tab(page), TZ)
    assert event and event.start_at and event.start_at.isoformat() == "2026-12-13T18:00:00+02:00"
    assert event.city == "באר שבע"


def test_regional_city_is_the_locality_ending_the_place() -> None:
    assert _city(GANRAVE, "מועדון וותיקים בן שמן") == "בן שמן"
    assert _city(GANRAVE, "אודיטוריום בניין הספרייה במועצה") == GANRAVE.city  # not ניין inside בניין
    assert _city(OMER, "בית התרבות, גבעת ברנר") == "עומר"  # a town's shop keeps its town
