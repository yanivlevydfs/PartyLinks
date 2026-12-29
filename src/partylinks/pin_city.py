"""City from the point: an Israeli event with a point and no city takes the town its point lies in.

~1,700 upcoming events in Israel had a point but no city (2.12.2026): a seller's pin with a bare venue name.
They missed the city filters, the city pages and the region logic. ``service.recompute_areas`` (after every
geocoding pass) gives each one the town of its point, so stored rows fill in without a manual write.

Towns: the configured cities (``enrichment.cities``, their ``radius_m``) and every GeoNames town the city text
knows (``places.all_cities``, ``places_min_population``+), each reaching its size radius but at least
``pin_city.min_radius_m``. The point takes the town whose centre is nearest among those it lies within; none
(open country): no city. Near a border the nearest centre can be the neighbour's (Menora Arena, Tel Aviv, is nearer
Givatayim's): the city nearly all listings at that very point name wins (``cities_by_point``). Never:

* nearest a smaller village (GeoNames, 500+ people, within its own radius): the point is in that village;
* a GeoNames spelling of a configured city ("פתח תיקוה"), a neighbourhood or an unofficial name
  (``pin_city.skip_towns``: "יפא", "אבו תור") or a name with no Hebrew letter;
* inside ``pin_city.no_city_areas`` (beyond the Green Line, Aqaba, Taba): there a Palestinian town or a city
  abroad sits beside an Israeli one, so only ``no_city_area_towns`` count, close to their centre (East
  Jerusalem within 4 km of Jerusalem's, not Abu Dis or Bethlehem);
* for an event abroad (a country): the caller passes only rows without one.

Towns sit in a grid of ~11 km cells: a look-up reads one cell's few towns, not all ~240.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Iterable

from partylinks.config import EnrichmentSettings, PinCitySettings
from partylinks.enrichment import meters
from partylinks.places import PlaceIndex, all_cities, israeli_places

_LETTER = re.compile(r"[א-ת]")
_CELL = 0.1  # degrees (~11 km of latitude): no town reaches farther than one cell (Jerusalem: 12 km)

type Point = tuple[float, float]
type Town = tuple[str | None, Point, float]  # canonical name (None: a village we don't name), centre, reach


def _cell(lat: float, lon: float) -> tuple[int, int]:
    return math.floor(lat / _CELL), math.floor(lon / _CELL)


def _inside(point: Point, polygon: list[tuple[float, float]]) -> bool:
    """Ray casting over [lat, lon] corners."""
    lat, lon = point
    inside = False
    for (lat1, lon1), (lat2, lon2) in zip(polygon, polygon[1:] + polygon[:1], strict=True):
        if (lat1 > lat) != (lat2 > lat) and lon < lon1 + (lat - lat1) * (lon2 - lon1) / (lat2 - lat1):
            inside = not inside
    return inside


def point_key(lat: float, lon: float) -> Point:
    """One place: ~10 m."""
    return round(lat, 4), round(lon, 4)


def cities_by_point(
    rows: Iterable[tuple[float | None, float | None, str | None]], cfg: PinCitySettings
) -> dict[Point, str]:
    """Point -> the city that ``cfg.point_share`` of the listings there (that name one) give, ``cfg.point_min`` or
    more of them. A bare majority is no proof: 8 of 13 put Kiryat Motzkin's theatre in Haifa."""
    votes: dict[Point, Counter[str]] = {}
    for lat, lon, city in rows:
        if city and lat is not None and lon is not None:
            votes.setdefault(point_key(lat, lon), Counter())[city] += 1
    top = {point: (*cities.most_common(1)[0], cities.total()) for point, cities in votes.items()}
    return {point: city for point, (city, n, total) in top.items() if n >= cfg.point_min and n >= cfg.point_share * total}


class PinCities:
    """``city_at(lat, lon)``: the canonical Israeli town of a point, or None."""

    def __init__(self, settings: EnrichmentSettings) -> None:
        cfg = settings.pin_city
        self.enabled = cfg.enabled
        configured = PlaceIndex(settings.cities)
        skip = set(cfg.skip_towns)
        towns: list[Town] = []
        for i, town in enumerate(all_cities(settings.cities, settings.places_min_population)):
            own = i < len(settings.cities)  # all_cities lists the configured cities first
            if town.center is None or town.he in skip or not _LETTER.search(town.he):
                continue
            if not own and any(configured.is_place(n) for n in (town.he, town.en, *town.aliases)):
                continue  # GeoNames' spelling of a configured city ("פתח תיקוה")
            towns.append((town.he, town.center, town.radius_m if own else max(town.radius_m, cfg.min_radius_m)))
        # Smaller GeoNames villages (500+) are no town of their own here, but a point nearest one is in that
        # village, not in the bigger town next door (Kibbutz Yifat's museum). Within its own radius: no city.
        big = {v.he for v in israeli_places(settings.places_min_population)}  # towns above, or a city's own entry
        towns += [(None, v.center, v.radius_m) for v in israeli_places(0) if v.center and v.he not in big]
        self._grid: dict[tuple[int, int], list[Town]] = {}
        for town in towns:
            (lat, lon), reach = town[1], town[2]
            dlat = reach / 111_000
            dlon = dlat / math.cos(math.radians(lat))
            (r0, c0), (r1, c1) = _cell(lat - dlat, lon - dlon), _cell(lat + dlat, lon + dlon)
            for r in range(r0, r1 + 1):
                for c in range(c0, c1 + 1):
                    self._grid.setdefault((r, c), []).append(town)
        self._areas = [p for p in cfg.no_city_areas if len(p) >= 3]
        allowed = [(t, c, cfg.no_city_area_towns[t]) for t, c, _ in towns if t and t in cfg.no_city_area_towns]
        # The settlements: GeoNames lists them outside Israel's towns, so their name and point come from config.
        self._area_towns = [*allowed, *((name, (lat, lon), reach) for name, lat, lon, reach in cfg.area_towns)]

    def beyond(self, lat: float | None, lon: float | None) -> bool:
        """A point in a no-city area (beyond the Green Line, Aqaba, Taba) outside every Israeli town there: a
        Palestinian town or open country, never shown on the site (the owner's rule, 2.12.2026)."""
        if not self.enabled or lat is None or lon is None:
            return False
        point = (lat, lon)
        return any(_inside(point, area) for area in self._areas) and self.city_at(lat, lon) is None

    def city_at(self, lat: float | None, lon: float | None) -> str | None:
        if not self.enabled or lat is None or lon is None:
            return None
        point = (lat, lon)
        if any(_inside(point, area) for area in self._areas):
            near = [(d, t) for t, c, reach in self._area_towns if (d := meters(c, point)) <= reach]
            return min(near)[1] if near else None
        near = [
            (d, name or "")
            for name, center, reach in self._grid.get(_cell(lat, lon), ())
            if (d := meters(center, point)) <= reach
        ]
        return (min(near)[1] or None) if near else None
