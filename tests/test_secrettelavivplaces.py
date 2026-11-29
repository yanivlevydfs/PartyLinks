from datetime import date, datetime, timedelta

from partylinks.config import get_settings
from partylinks.enrichment import Enricher
from partylinks.parsing import zone
from partylinks.scrapers.secrettelavivplaces import (
    SecretTelAvivPlacesSettings,
    build_lookups,
    happy_hour_days,
    parse_happy_hour,
    parse_place,
    parse_restaurant,
)
from partylinks.venues import PLACE_LISTING

TZ = "Asia/Jerusalem"
S = SecretTelAvivPlacesSettings(
    cron="0 0 * * *",
    place_days=3,
    happy_hour_days=7,
    place_categories={"Museum": "museums"},
    bar_genres={"Club": "nightclubs"},
)
TODAY = date(2026, 11, 29)  # a Sunday
LOOKUPS = build_lookups(
    locations=[
        {
            "id": "l2",
            "entity_id": "r1",
            "location_number": 2,
            "location_address_hebrew": "דיזנגוף 99, תל אביב-יפו",
            "location_lat": 32.08,
            "location_long": 34.77,
            "location_city": "tlv",
            "status_open": True,
        },
        {
            "id": "l1",
            "entity_id": "r1",
            "location_number": 1,
            "location_address_hebrew": "השומר 7, תל אביב-יפו, ישראל",
            "location_lat": 32.0685,
            "location_long": 34.7699,
            "location_city": "tlv",
            "location_neighborhood": "n1",
            "status_open": True,
        },
        {"id": "l3", "entity_id": "r1", "location_number": 3, "status_open": False},
        {
            "id": "l4",
            "entity_id": "p1",
            "location_number": 1,
            "location_address_hebrew": "שאול המלך 27, תל אביב",
            "location_lat": 32.077,
            "location_long": 34.786,
            "location_city": "tlv",
        },
        {"id": "l5", "entity_id": "p2", "location_number": 1, "location_lat": 32.1, "location_long": 34.8},
    ],
    categories=[
        {"id": "cafe", "category_name_english": "Cafe", "category_name_hebrew": "בית קפה"},
        {"id": "club", "category_name_english": "Club", "category_name_hebrew": "מועדון"},
        {"id": "museum", "category_name_english": "Museum", "category_name_hebrew": "מוזיאון"},
        {"id": "hospital", "category_name_english": "Hospital", "category_name_hebrew": "בית חולים"},
    ],
    cities=[{"id": "tlv", "city_name_hebrew": "תל אביב-יפו"}],
    hoods=[{"id": "n1", "neighborhood_name_hebrew": "לב העיר"}],
    index=[{"source_id": "r1", "price": "$$", "has_deal": True, "deal_offer_he": "כוס יין מתנה"}],
)
RESTAURANT = {
    "id": "r1",
    "slug": "yonita",
    "restaurant_name": "Yonita",
    "restaurant_name_hebrew": "יוניתה",
    "description_hebrew": "בית קפה שכונתי עם ג'אז חי בחמישי",
    "restaurant_category": "cafe",
    "bar_category": "club",
    "kosher": True,
    "vegan": True,
    "upscale": False,
    "instagram_link": "https://www.instagram.com/yonitacafe/",
    "book_a_table_link": "https://ontopo.com/he/il/page/yonita",
    "photo_wide": "https://base44.app/api/apps/x/files/wide.jpg",
    "photo_square": "https://base44.app/api/apps/x/files/square.jpg",
    "status_open": True,
}


def test_restaurant_is_an_all_day_place_per_branch_per_day() -> None:
    events = parse_restaurant(RESTAURANT, LOOKUPS, S, TZ, TODAY)
    assert len(events) == 2 * 3  # 2 open branches (the closed one dropped) x place_days
    first = events[0]
    assert str(first.url) == "https://secrettelaviv.app/restaurant/yonita"  # the first branch: the page itself
    assert str(events[3].url) == "https://secrettelaviv.app/restaurant/yonita#l2"
    assert first.title == "יוניתה" and first.venue_name == "יוניתה"
    assert first.start_at == datetime(2026, 11, 29, tzinfo=zone(TZ)) and first.end_at is None
    assert [e.start_at.date() for e in events[:3] if e.start_at] == [TODAY + timedelta(days=n) for n in range(3)]
    assert (first.address, first.city, first.latitude) == ("השומר 7, תל אביב-יפו, ישראל", "תל אביב-יפו", 32.0685)
    assert first.source_genres == ["restaurants", "bars", "nightclubs", "kosher"]
    assert first.images == ["https://base44.app/api/apps/x/files/wide.jpg"]
    assert first.extra[PLACE_LISTING] is True
    assert first.extra["deal"] == "כוס יין מתנה" and first.extra["price_level"] == 2
    assert first.extra["hood"] == "לב העיר" and "hood" not in events[3].extra
    assert first.extra["tags"] == ["בית קפה", "מועדון", "טבעוני", "כשר"]
    assert first.extra["website"] == "https://ontopo.com/he/il/page/yonita"
    assert len({e.source_event_id for e in events}) == len(events)


def test_genres_come_only_from_the_declared_words() -> None:
    settings = get_settings()
    enricher = Enricher(settings.enrichment, settings.timezone)
    enriched = enricher.enrich(parse_restaurant(RESTAURANT, LOOKUPS, S, TZ, TODAY)[0])
    assert enriched is not None
    assert {"restaurants", "bars", "nightclubs", "kosher"} <= set(enriched.genres)
    assert "jazz" not in enriched.genres  # "ג'אז חי" in its description is not an event
    upscale = parse_restaurant(
        RESTAURANT | {"upscale": True, "bar_category": None, "kosher": False}, LOOKUPS, S, TZ, TODAY
    )
    assert upscale[0].source_genres == ["restaurants", "fine dining"]


def test_happy_hour_runs_on_its_days_after_midnight_too() -> None:
    hh = {
        "id": "h1",
        "restaurant_id": "r1",
        "description_he": "1+1 על כל האלכוהול",
        "start_time": "22:00",
        "end_time_type": "close",
        "end_time": "02:00",
        "days_of_week": [0.0, 4.0],
    }  # Sunday, Thursday
    slots = happy_hour_days(hh, TODAY, 7, TZ)
    assert [s.date() for s, _ in slots] == [date(2026, 11, 29), date(2026, 12, 3)]
    assert slots[0][1] == datetime(2026, 11, 30, 2, 0, tzinfo=zone(TZ))
    events = parse_happy_hour(hh, RESTAURANT, LOOKUPS, S, TZ, TODAY - timedelta(days=7))  # a week ago: all past
    assert events == []
    future = date.today() + timedelta(days=1)
    events = parse_happy_hour(hh | {"days_of_week": list(range(7))}, RESTAURANT, LOOKUPS, S, TZ, future)
    assert len(events) == 7
    e = events[0]
    assert e.title == "האפי האוור ביוניתה" and e.description == "1+1 על כל האלכוהול"
    assert (
        str(e.url) == "https://secrettelaviv.app/restaurant/yonita#happy-hour"
    )  # its own card beside the restaurant's
    assert e.source_genres == ["happy hour", "kosher"] and e.extra["deal"] == "1+1 על כל האלכוהול"
    assert e.latitude == 32.0685  # the first branch
    assert parse_happy_hour(hh | {"start_time": "", "end_time": None}, RESTAURANT, LOOKUPS, S, TZ, future) == []


def test_places_only_in_outing_categories() -> None:
    museum = {
        "id": "p1",
        "slug": "tel-aviv-museum-of-art",
        "place_name": "Tel Aviv Museum of Art",
        "place_name_hebrew": "מוזיאון תל אביב לאמנות",
        "place_category": "museum",
        "website_link": "https://www.tamuseum.org.il/",
        "photo_square": "https://base44.app/x/sq.jpg",
    }
    events = parse_place(museum, LOOKUPS, S, TZ, TODAY)
    assert len(events) == 3
    assert str(events[0].url) == "https://secrettelaviv.app/place/tel-aviv-museum-of-art"
    assert events[0].source_genres == ["museums"] and events[0].extra["tags"] == ["מוזיאון"]
    assert events[0].extra["website"] == "https://www.tamuseum.org.il/"
    assert events[0].images == ["https://base44.app/x/sq.jpg"]
    hospital = museum | {"id": "p2", "slug": "ichilov", "place_category": "hospital"}
    assert parse_place(hospital, LOOKUPS, S, TZ, TODAY) == []


def test_rows_without_slug_name_or_branch_are_skipped() -> None:
    assert parse_restaurant(RESTAURANT | {"slug": None}, LOOKUPS, S, TZ, TODAY) == []
    assert (
        parse_restaurant(RESTAURANT | {"restaurant_name": "", "restaurant_name_hebrew": ""}, LOOKUPS, S, TZ, TODAY)
        == []
    )
    assert parse_restaurant(RESTAURANT | {"id": "nowhere"}, LOOKUPS, S, TZ, TODAY) == []
    no_site = parse_restaurant(RESTAURANT | {"book_a_table_link": "https://instagram.com/x"}, LOOKUPS, S, TZ, TODAY)
    assert "website" not in no_site[0].extra


def test_a_club_gets_no_daily_card_a_restaurant_club_stays_a_restaurant() -> None:
    nights = S.model_copy(update={"event_night_kinds": ["Club"]})
    club = RESTAURANT | {"restaurant_category": None}
    assert parse_restaurant(club, LOOKUPS, nights, TZ, TODAY) == []  # open on party nights only
    both = parse_restaurant(RESTAURANT, LOOKUPS, nights, TZ, TODAY)
    assert both and both[0].source_genres == ["restaurants", "kosher"]


def test_a_kosher_place_has_no_shabbat_card() -> None:
    week = S.model_copy(update={"place_days": 7})
    kosher = parse_restaurant(RESTAURANT, LOOKUPS, week, TZ, TODAY)  # Sunday 29.11 to Saturday 5.12, two branches
    assert {e.start_at.weekday() for e in kosher if e.start_at} == {0, 1, 2, 3, 4, 6}  # no Saturday (5)
    plain = parse_restaurant(RESTAURANT | {"kosher": False}, LOOKUPS, week, TZ, TODAY)
    assert len(plain) == 2 * 7 and len(kosher) == 2 * 6
