"""Geocoder queries built from what sellers write in their address / venue fields."""

from types import SimpleNamespace

from partylinks.geo import candidates


def place(address: str | None = None, venue: str | None = None, city: str | None = None) -> SimpleNamespace:
    return SimpleNamespace(address=address, venue_name=venue, city=city, in_target_city=False)


def test_ogo_parenthesised_venue_and_english_city() -> None:
    queries = candidates(place("(Rotch) Rothschild St 64, Rishon LeZion", city="ראשון לציון"))
    assert "Rothschild St 64, Rishon LeZion" in queries  # the bare English address: Nominatim's hit
    assert not any("(Rotch)" in q for q in queries)


def test_street_inside_the_venue_field() -> None:
    queries = candidates(place(venue="ויצו רחוב ראש פינה 12", city="רמת גן"))
    assert any(q.startswith("ראש פינה 12") for q in queries)


def test_country_alone_is_no_address() -> None:
    assert not any(q.startswith("Israel") for q in candidates(place("Israel")))


def test_a_street_named_after_another_town_is_no_contradiction() -> None:
    """ "שוהם 73, חריש" is Shoham Street in Harish: OSM's answer there was refused as "not in Shoham" (Nov 2026)."""
    from partylinks.config import get_settings
    from partylinks.enrichment import Enricher
    from partylinks.geo import Geocoder

    cfg = get_settings()
    enricher = Enricher(cfg.enrichment, cfg.timezone)
    geo = Geocoder(cfg.geocoding, enricher.areas, cfg.enrichment.target_city.aliases, None, cfg.enrichment.cities)  # type: ignore[arg-type]
    harish = (32.4676477, 35.0455838)  # OSM: Shoham Street, Avnei Hen, Harish
    assert geo._bad(place("שוהם 73", "אולם תרבות", "חריש"), harish) is None
    assert geo._bad(place("(מתנ''ס חריש) Shoham St 73, Harish", "מתנ''ס חריש", "חריש"), harish) is None
    # A place word with no town of its own still decides: Kibbutz HaGoshrim is not in the Negev.
    assert geo._bad(place(None, "קיבוץ הגושרים"), (31.25, 34.79)) == "region"
    # The city field names the town before a town in the venue's street: Harish, not Shoham.
    assert enricher.canonical_city("חריש", None, "אולם תרבות חריש - כתובת: רח' שוהם 73 (מסומן)") == "חריש"


def test_an_address_names_its_town_last() -> None:
    """ "כובשי אילת" is a street in Dimona: the town is the last part of the address (Nov 2026)."""
    from partylinks.config import get_settings
    from partylinks.enrichment import Enricher

    cfg = get_settings()
    enricher = Enricher(cfg.enrichment, cfg.timezone)
    assert enricher.canonical_city(None, "תיאטרון דימונה DimonaTheater, כובשי אילת, דימונה, ישראל") == "דימונה"
    assert enricher.canonical_city(None, "שדרות ירושלים 19, תל אביב") == "תל אביב"
    assert enricher.canonical_city(None, "רחוב הרצל 5, חולון, Israel") == "חולון"


def test_a_hall_or_address_naming_its_town_beats_the_sellers_city() -> None:
    """Eventim filed Afula's culture hall under Haifa, Eventer the Sherover theatre under Tel Aviv (Nov 2026)."""
    from partylinks.config import get_settings
    from partylinks.enrichment import Enricher

    cfg = get_settings()
    city = Enricher(cfg.enrichment, cfg.timezone).canonical_city
    assert city("חיפה", None, "היכל התרבות עפולה") == "עפולה"
    assert city("באר שבע", None, "תיאטראות אילת") == "אילת"
    assert city("תל אביב", None, "שרובר תיאטרון ירושלים") == "ירושלים"
    assert city("כפר סבא", 'UpTown Music Club - קרית עתידים, ת"א', "UpTown") == "תל אביב"
    # No town named whole: the city field stays.
    assert city("תל אביב", None, "תיאטרון גשר") == "תל אביב"
    assert city("גבעתיים", "שדה בוקר 10", "מרכז קהילתי שדה בוקר") == "גבעתיים"
    assert city("חריש", "רח' שוהם 73", "אולם תרבות חריש") == "חריש"
    # A village under its council keeps its name.
    assert city("נווה ירק", None, "היכל התרבות דרום השרון") == "נווה ירק"


def test_a_pinned_venue_name_decides_over_the_sellers_city() -> None:
    """The Khan theatre's shows at ZOA House (Tel Aviv) came with the Khan's city, Jerusalem; "גן לאומי מגדל צדק"
    (Rosh HaAyin) names the Galilee town Migdal. Both were refused as "region" though pinned by hand (Nov 2026)."""
    from partylinks.config import get_settings
    from partylinks.enrichment import Enricher
    from partylinks.geo import Geocoder

    cfg = get_settings()
    enricher = Enricher(cfg.enrichment, cfg.timezone)
    geo = Geocoder(cfg.geocoding, enricher.areas, cfg.enrichment.target_city.aliases, None, cfg.enrichment.cities)  # type: ignore[arg-type]
    for row in (place(None, "בית ציוני אמריקה", "ירושלים"), place(None, "גן לאומי מגדל צדק")):
        pin = geo._pin(row)
        assert pin is not None and geo._bad(row, pin) is None
    # A pin found only in the address still answers to the city field.
    assert geo._bad(place("קיבוץ הגושרים"), (31.25, 34.79)) == "region"


def test_a_pinned_venue_in_its_own_town_ignores_place_words_in_its_text() -> None:
    """424 events pinned by hand were refused as "region": with the city dropped, "חזון" (the Galilee's Hazon) in
    "בית החזון איש", Kfar Saba's hall at "ירושלים 33", Meitar's music school at Ein HaMifratz, Givat Ada's "עומר 4"
    and Rosh HaAyin's "Ramat ha-Golan St" decided over the town (Nov 2026)."""
    from partylinks.config import get_settings
    from partylinks.enrichment import Enricher
    from partylinks.geo import Geocoder

    cfg = get_settings()
    enricher = Enricher(cfg.enrichment, cfg.timezone)
    geo = Geocoder(cfg.geocoding, enricher.areas, cfg.enrichment.target_city.aliases, None, cfg.enrichment.cities)  # type: ignore[arg-type]
    for row in (
        place(None, "חזון לדורות - בית החזון איש", "בני ברק"),
        place("ירושלים 33", "היכל התרבות כפר סבא", "כפר סבא"),
        place(None, "מיתר - בית ספר למוזיקה, עין המפרץ", "עין המפרץ"),
        place(None, "בית התרבות בנימינה-גבעת עדה | עומר 4", "בנימינה"),
        place("Ramat ha-Golan St 19", "מחלקת נוער וצעירים ראש העין", "ראש העין"),
    ):
        pin = geo._pin(row)
        assert pin is not None and geo._bad(row, pin) is None, row.venue_name
    # A pin in another town than the city field still answers to the text: the Galilee kibbutz pinned in Tel Aviv.
    geo._pins["קיבוץ הגושרים"] = (32.0734714, 34.7800344)
    assert geo._bad(place(None, "קיבוץ הגושרים", "באר שבע"), (32.0734714, 34.7800344)) == "region"


def test_tel_aviv_street_keywords_do_not_judge_another_town() -> None:
    """ "הרצל 71, רמת גן" and "החשמונאים 13, אילת" were held to Tel Aviv's Herzl / Hashmonaim areas: every answer
    refused and cached as not found, the events off the map for good (29.11.2026)."""
    from datetime import datetime

    from partylinks.config import get_settings
    from partylinks.db import GeoCacheRow
    from partylinks.enrichment import Enricher
    from partylinks.geo import KEYWORD_RULE_FIXED, Geocoder

    cfg = get_settings()
    enricher = Enricher(cfg.enrichment, cfg.timezone)
    geo = Geocoder(cfg.geocoding, enricher.areas, cfg.enrichment.target_city.aliases, None, cfg.enrichment.cities)  # type: ignore[arg-type]

    def hit(query: str, lat: float, lon: float, city: str) -> GeoCacheRow:
        return GeoCacheRow(query=query, found=True, latitude=lat, longitude=lon, kind="tertiary", city=city)

    ramat_gan = hit("הרצל 71, רמת גן", 32.0819823, 34.8166592, "רמת גן")  # OSM: Herzl Street, Ramat Gan
    eilat = hit("החשמונאים 13, אילת", 29.5511649, 34.9332711, "אילת")  # OSM: HaHashmonaim, Eilat
    for answer, town in ((ramat_gan, "רמת גן"), (eilat, "אילת")):
        assert geo._fits(answer.query, answer), answer.query
        row = SimpleNamespace(address=answer.query, venue_name=answer.query, city=town, in_target_city=None)
        assert geo._trusted(row, answer), answer.query
        # Misses cached by the old rule are asked again now, not after retry_failed_days.
        assert geo._keyword_refused(answer.query)
    assert KEYWORD_RULE_FIXED < datetime.now(KEYWORD_RULE_FIXED.tzinfo)
    # The named town still holds: a Herzl Street in Eilat is no answer for Ramat Gan.
    assert not geo._fits(ramat_gan.query, hit(ramat_gan.query, 29.5511649, 34.9332711, "אילת"))
    # In Tel Aviv the keywords still judge: "הרצל 71, תל אביב" answered far from the Herzl area is refused.
    assert not geo._fits("הרצל 71, תל אביב", hit("הרצל 71, תל אביב", 32.1100, 34.8400, "תל אביב-יפו"))
    assert not geo._keyword_refused("הרצל 71, תל אביב")
    assert not geo._keyword_refused("יפה נוף 2, חדרה")  # no Tel Aviv keyword: its misses wait as before


def test_haberfeld_stadium_is_pinned_over_leaans_street_answer() -> None:
    """Leaan's "אצטדיון הברפלד | שדרות מרילנד 1" took Nominatim's answer for the street, Minster Blvd, 1.4 km from the
    stadium the IFA pins: the 18.12.2026 game stayed two cards. The pin is OSM's stadium (way 80798213)."""
    from partylinks.config import get_settings
    from partylinks.enrichment import Enricher, meters
    from partylinks.geo import Geocoder

    cfg = get_settings()
    enricher = Enricher(cfg.enrichment, cfg.timezone)
    geo = Geocoder(cfg.geocoding, enricher.areas, cfg.enrichment.target_city.aliases, None, cfg.enrichment.cities)  # type: ignore[arg-type]
    row = place("שדרות מרילנד 1", "אצטדיון הברפלד", "ראשון לציון")
    pin = geo._pin(row)
    assert pin is not None and geo._bad(row, pin) is None
    assert meters(pin, (31.9749672, 34.7527125)) < 20  # the IFA's stadium point
