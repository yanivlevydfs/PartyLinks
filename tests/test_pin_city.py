"""City from the point (partylinks.pin_city), with the real settings' towns and areas."""

from __future__ import annotations

import pytest

from partylinks.config import get_settings
from partylinks.pin_city import PinCities, cities_by_point, point_key


@pytest.fixture(scope="module")
def pins() -> PinCities:
    return PinCities(get_settings().enrichment)


@pytest.mark.parametrize(
    ("point", "city"),
    [
        ((32.08, 34.78), "תל אביב"),  # the centre
        ((32.053, 34.755), "תל אביב"),  # Jaffa: GeoNames' "יפא" is a neighbourhood (skip_towns)
        ((32.113, 34.80), "תל אביב"),  # Ramat Aviv
        ((32.81, 34.99), "חיפה"),
        ((32.70, 35.30), "נצרת"),  # a GeoNames town, not a configured city
        ((32.087, 34.887), "פתח תקווה"),  # the configured spelling, not GeoNames' "פתח תיקוה"
        ((31.7767, 35.2345), "ירושלים"),  # the Old City: beyond the Green Line, within 4 km of Jerusalem
        ((31.767, 35.233), "ירושלים"),  # Abu Tor: a neighbourhood, not a town
        ((29.556, 34.95), "אילת"),
    ],
)
def test_a_point_in_a_town_takes_its_name(pins: PinCities, point: tuple[float, float], city: str) -> None:
    assert pins.city_at(*point) == city


@pytest.mark.parametrize(
    "point",
    [
        (30.9, 34.6),  # open country in the Negev
        (32.6738, 35.2250),  # HaEmek Museum, Kibbutz Yifat (a village under 2,000): not a bigger town nearby
        (31.705, 35.202),  # Bethlehem, 8 km from Jerusalem's centre
        (31.762, 35.262),  # Abu Dis
        (32.31, 35.029),  # Tulkarm, 2.6 km from Bat Hefer
        (29.53, 35.0),  # Aqaba, beside Eilat
        (29.49, 34.89),  # Taba
        (31.50, 34.46),  # Gaza
        (52.52, 13.40),  # Berlin
    ],
)
def test_no_town_across_the_line_abroad_or_in_open_country(pins: PinCities, point: tuple[float, float]) -> None:
    assert pins.city_at(*point) is None


def test_disabled_or_no_point(pins: PinCities) -> None:
    assert pins.city_at(None, 34.78) is None
    settings = get_settings().enrichment.model_copy(deep=True)
    settings.pin_city.enabled = False
    assert PinCities(settings).city_at(32.08, 34.78) is None


def test_settlements_beyond_the_green_line_get_their_town_but_palestinian_towns_none() -> None:
    """The owner's rule (2.12.2026): Israeli towns beyond the Green Line get a city from their pin (pin_city.area_towns,
    from Wikidata); a Palestinian town beside one never takes its name."""
    from partylinks.config import Settings
    from partylinks.pin_city import PinCities

    pc = PinCities(Settings().enrichment)
    towns = {
        "אריאל": (32.1061, 35.1878), "מעלה אדומים": (31.775, 35.2981), "מודיעין עילית": (31.9333, 35.0429),
        "ביתר עילית": (31.6978, 35.1153), "אפרת": (31.6581, 35.1531), "קריית ארבע": (31.5283, 35.1186),
        "ירושלים": (31.825, 35.2417),  # Pisgat Ze'ev
    }  # fmt: skip
    for name, (lat, lon) in towns.items():
        assert pc.city_at(lat, lon) == name, name
    palestinian = {
        "Ramallah": (31.9038, 35.2034), "Bethlehem": (31.7054, 35.2024), "Hebron": (31.5326, 35.0998),
        "Salfit": (32.0847, 35.1806), "Nablus": (32.2211, 35.2544), "Qalqilya": (32.1897, 34.9706),
        "al-Eizariya": (31.7713, 35.2589), "Beit Jala": (31.7158, 35.1872), "Abu Dis": (31.7623, 35.2614),
    }  # fmt: skip
    for name, (lat, lon) in palestinian.items():
        assert pc.city_at(lat, lon) is None, name


def test_the_other_listings_at_a_point_name_its_city(pins: PinCities) -> None:
    """Prod, 29.12.2026: Menora Arena in Tel Aviv is nearer Givatayim's centre, so listings with no city went there."""
    arena = (32.0611271, 34.7913062)
    assert pins.city_at(*arena) == "גבעתיים"
    cfg = get_settings().enrichment.pin_city
    said = cities_by_point([(*arena, "תל אביב")] * 92 + [(*arena, "גבעתיים")] * 7 + [(32.08, 34.78, "חולון")], cfg)
    assert said == {point_key(*arena): "תל אביב"}  # one listing alone says nothing
    # nor does a bare majority: Kiryat Motzkin's theatre is not in Haifa
    assert cities_by_point([(*arena, "חיפה")] * 8 + [(*arena, "קריית מוצקין")] * 5, cfg) == {}
