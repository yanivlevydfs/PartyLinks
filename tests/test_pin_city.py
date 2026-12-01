"""City from the point (partylinks.pin_city), with the real settings' towns and areas."""

from __future__ import annotations

import pytest

from partylinks.config import get_settings
from partylinks.pin_city import PinCities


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
