"""Weather forecast for events: ``GET /weather?lat=..&lng=..``.

Source: MET Norway's Locationforecast (api.met.no), free for any use with an identifying
User-Agent: hourly for the next ~2.5 days, then every 6 hours up to ~9.5 days; every slot it gives is shown (its
forecast's own end is the horizon, no fixed day count). Positions are
rounded to 0.1° (~10 km), so every event of a city shares one forecast. A forecast is kept at
least an hour (longer if MET's ``Expires`` says so; MET updates about hourly), one fetch per
place at a time, and saved to ``weather_cache.json`` beside the database so a deploy or restart
never refetches. Browsers keep it 15 minutes on top. The site picks each event's start slot.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import threading
import time
from datetime import datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Annotated, Any
from weakref import WeakKeyDictionary

import httpx
from fastapi import APIRouter, HTTPException, Query, Request, Response
from tenacity import AsyncRetrying, retry_if_exception, stop_after_attempt, wait_exponential

from partylinks.config import Settings, WeatherSettings, get_settings, project_path
from partylinks.places import PlaceIndex, all_cities

log = logging.getLogger(__name__)

# Tunables: settings.weather (config/settings.yaml).
LOCK_POOL = 64  # cells share this many locks per event loop: bounded, whatever cells callers make up

router = APIRouter(tags=["weather"])
# (lat, lng) cell -> (expires at, slots); one fetch per cell at a time.
_cache: dict[tuple[float, float], tuple[float, list[list[Any]]]] = {}
# Per event loop: the site's loop and the mail digest's asyncio.run() each get their own (an asyncio
# lock is bound to one loop); a pool, not a lock per cell, so made-up cells cannot grow it.
_locks: WeakKeyDictionary[asyncio.AbstractEventLoop, list[asyncio.Lock]] = WeakKeyDictionary()
_loaded_from: Path | None = None
_fetched_at: list[float] = []


def _lock(cell: tuple[float, float]) -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    pool = _locks.get(loop) or _locks.setdefault(loop, [asyncio.Lock() for _ in range(LOCK_POOL)])
    return pool[hash(cell) % LOCK_POOL]


def _may_fetch(cfg: WeatherSettings) -> bool:
    now = time.time()
    _fetched_at[:] = [t for t in _fetched_at if t > now - cfg.fetch_window_seconds]
    if len(_fetched_at) >= cfg.max_fetches:
        return False
    _fetched_at.append(now)
    return True


def cache_file(settings: Settings) -> Path:
    """On the data volume (data/, Railway's /app/data)."""
    return project_path("data") / "weather_cache.json"


def _load(path: Path) -> None:
    global _loaded_from
    if _loaded_from == path:
        return
    _loaded_from = path
    try:
        rows = json.loads(path.read_text("utf-8"))
        now = time.time()
        # Expired ones too, until their last slot has passed: refetched on first use, still there to fall
        # back on when MET is down. MET's own data sets the window, not a fixed day count.
        rows = [r for r in rows if r[3] and (r[2] > now or _ends(r[3]) > now)]
        _cache.update({(lat, lng): (expires, slots) for lat, lng, expires, slots in rows})
    except (OSError, ValueError, TypeError) as exc:
        if path.exists():
            log.warning("weather cache %s unreadable: %s", path, exc)


def _ends(slots: list[list[Any]]) -> float:
    """When the forecast's last slot ends (epoch seconds): past it, the forecast holds nothing to show."""
    try:
        last = slots[-1]
        return datetime.fromisoformat(last[0]).timestamp() + last[4] * 3600
    except (IndexError, TypeError, ValueError):
        return 0.0  # not MET's shape: nothing worth keeping


def cached_slots(settings: Settings, lat: float, lng: float) -> list[list[Any]]:
    """The place's last forecast, from the cache only (never fetches): for code that cannot wait on MET,
    such as the home rows (partylinks.smartrails). [] when no visitor asked for that place yet."""
    _load(cache_file(settings))
    hit = _cache.get((round(lat, 1), round(lng, 1)))
    return hit[1] if hit else []


def _retryable(exc: BaseException) -> bool:
    """MET's edge answers 502/503 or cuts the body off in bursts: worth another try. A 4xx is not."""
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code >= 500 or exc.response.status_code == 429
    return isinstance(exc, (httpx.TransportError, ValueError))  # ValueError: cut-off JSON


async def _get_met(cell: tuple[float, float], user_agent: str, cfg: WeatherSettings) -> httpx.Response:
    async with httpx.AsyncClient(timeout=cfg.timeout_seconds, headers={"User-Agent": user_agent}) as client:
        async for attempt in AsyncRetrying(
            stop=stop_after_attempt(cfg.attempts),
            wait=wait_exponential(multiplier=cfg.retry_seconds, max=8),
            retry=retry_if_exception(_retryable),
            reraise=True,
        ):
            with attempt:
                response = await client.get(cfg.url, params={"lat": cell[0], "lon": cell[1]})
                response.raise_for_status()
                response.json()  # a cut-off body raises here, inside the retry
                return response
    raise AssertionError("unreachable: the last try returns or raises")


_save_lock = threading.Lock()  # the run queue's threads (one event loop each) save at once too


def _save(path: Path) -> None:
    with _save_lock:
        _save_locked(path)


def _save_locked(path: Path) -> None:
    now = time.time()
    for cell in [c for c, (expires, slots) in _cache.items() if expires < now and (not slots or _ends(slots) <= now)]:
        del _cache[cell]  # failures and forecasts that have run out: nothing to fall back on, so nothing to keep
    rows = [[lat, lng, expires, slots] for (lat, lng), (expires, slots) in _cache.items() if slots]
    # Its own temporary file per process (web, worker) and one save at a time within it (the lock): with one
    # shared ``.tmp`` the second replace found it already moved (ENOENT, 5.12.2026).
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(rows, separators=(",", ":")), "utf-8")
        tmp.replace(path)
    except OSError as exc:
        log.warning("weather cache %s not saved: %s", path, exc)


def parse_forecast(payload: dict[str, Any]) -> list[list[Any]]:
    """MET timeseries -> [[time, symbol, °C, mm, hours], ...]: the sky over the next `hours` from `time`."""
    slots: list[list[Any]] = []
    for step in (payload.get("properties") or {}).get("timeseries") or []:
        data = step.get("data") or {}
        for hours, key in ((1, "next_1_hours"), (6, "next_6_hours")):
            period = data.get(key)
            if period and (symbol := (period.get("summary") or {}).get("symbol_code")):
                temp = ((data.get("instant") or {}).get("details") or {}).get("air_temperature")
                rain = (period.get("details") or {}).get("precipitation_amount")
                slots.append([step.get("time"), symbol, temp, rain, hours])
                break
    return slots


async def forecast(
    lat: float, lng: float, user_agent: str, path: Path, cfg: WeatherSettings | None = None
) -> list[list[Any]]:
    """Every slot MET gives for the cell, as far as its forecast reaches (the site, emails and the bot all
    read these): an event past the last slot gets none, never a guess."""
    return await _fetch(lat, lng, user_agent, path, cfg or get_settings().weather)


async def _fetch(lat: float, lng: float, user_agent: str, path: Path, cfg: WeatherSettings) -> list[list[Any]]:
    _load(path)
    cell = (round(lat, 1), round(lng, 1))
    async with _lock(cell):
        cached = _cache.get(cell)
        if cached and cached[0] > time.time():
            return cached[1]
        if not _may_fetch(cfg):
            log.warning("weather: %d MET fetches in %.0f min, %s waits", cfg.max_fetches, cfg.fetch_window_seconds / 60, cell)
            return cached[1] if cached else []
        try:
            response = await _get_met(cell, user_agent, cfg)
            slots, ttl = parse_forecast(response.json()), _ttl(response.headers.get("expires"), cfg.min_ttl_seconds)
        except (httpx.HTTPError, ValueError, AttributeError) as exc:  # AttributeError: JSON that is not MET's shape
            log.warning("weather for %s failed: %s: %s", cell, type(exc).__name__, exc)  # a timeout has no text
            slots, ttl = (cached[1] if cached else []), cfg.failure_ttl_seconds
        _cache[cell] = (time.time() + ttl, slots)
        _save(path)
        return slots


def _ttl(expires: str | None, floor: float) -> float:
    try:
        return max(floor, parsedate_to_datetime(expires).timestamp() - time.time()) if expires else floor
    except (TypeError, ValueError):
        return floor


_places: tuple[PlaceIndex, dict[str, tuple[float, float]]] | None = None


def _city_center(settings: Settings, name: str) -> tuple[float, float] | None:
    """A city name, in Hebrew or English, with or without its suffix ("תל אביב-יפו") -> its centre."""
    global _places
    if _places is None:
        cities = all_cities(settings.enrichment.cities, settings.enrichment.places_min_population)
        _places = PlaceIndex(cities), {c.he: c.center for c in cities if c.center}
    index, centers = _places
    return next((centers[he] for _, he in index.find(name) if he in centers), None)


# Places no list has (regional councils "חוף השרון", small towns): one Nominatim lookup per name ever,
# kept beside the forecast cache (misses too, so a typo is not asked again).
_found: dict[str, list[float] | None] = {}
_found_from: Path | None = None
_nominatim_lock = asyncio.Lock()  # the site's loop only (the mail digest uses _city_center alone)
_nominatim_down_until = 0.0  # after a failed lookup the next ones answer "unknown" at once, not one timeout each
# A settlement or a council's region, never a street or a building of the same name.
_PLACE_TYPES = {"city", "town", "village", "hamlet", "suburb", "municipality", "region", "county", "state_district"}


async def _looked_up(settings: Settings, name: str, path: Path) -> tuple[float, float] | None:
    global _found_from, _nominatim_down_until
    if _found_from != path:
        _found_from = path
        try:
            _found.update(json.loads(path.read_text("utf-8")))
        except (OSError, ValueError):
            pass
    key = name.strip()
    cfg = settings.weather
    if key not in _found and time.time() >= _nominatim_down_until:
        async with _nominatim_lock:  # Nominatim allows 1 request a second
            if key not in _found and time.time() >= _nominatim_down_until and _may_fetch(cfg):
                geo = settings.geocoding
                try:
                    async with httpx.AsyncClient(timeout=cfg.timeout_seconds, headers={"User-Agent": geo.user_agent}) as client:
                        # Same country codes as the geocoder: with "il" alone, Israeli localities that OSM files
                        # under "ps" (Oranit, Ma'ale Adumim...) were missed and a same-named street won.
                        hits = (await client.get(geo.url, params={"q": key, "format": "jsonv2", "limit": 5, "countrycodes": geo.country_codes})).json()
                    place = next((h for h in hits if h.get("addresstype") in _PLACE_TYPES), None)
                    _found[key] = [float(place["lat"]), float(place["lon"])] if place else None
                    tmp = path.with_suffix(".tmp")
                    tmp.write_text(json.dumps(_found, ensure_ascii=False), "utf-8")
                    tmp.replace(path)
                except (httpx.HTTPError, ValueError, KeyError, OSError, AttributeError, TypeError) as exc:
                    # AttributeError / TypeError: an error object instead of the list of hits
                    _nominatim_down_until = time.time() + cfg.failure_ttl_seconds
                    log.warning("weather place %r not looked up: %s", key, exc)
                await asyncio.sleep(1)
    point = _found.get(key)
    return (point[0], point[1]) if point else None


async def _place_slots(
    settings: Settings, lat: float | None, lng: float | None, city: str | None
) -> tuple[list[list[Any]] | None, int]:
    """A place's slots and how long a browser may keep them; None: the forecast is unavailable (MET down)."""
    cfg = settings.weather
    # An event placed only by its city (no exact point) takes the city centre's forecast: the configured
    # cities, then every GeoNames town (ערד, כפר ויתקין, מעלה אדומים... were 404s with the first alone).
    if lat is None or lng is None:
        # "קיבוץ יגור" / "מושב בית יצחק": the lists and Nominatim know the bare name.
        name = re.sub(r"^(קיבוץ|מושב|מושבה)\s+", "", (city or "").strip()) if city else ""
        center = _city_center(settings, city or "") or (name != city and _city_center(settings, name) or None)
        if center is None and name:
            center = await _looked_up(settings, name, cache_file(settings).with_name("weather_places.json"))
        if center is None:
            # Empty, not 404: an unknown place just shows no forecast, without a red line in every console.
            # Kept long only when the lookup answered; one skipped (upstream down, fetch cap) is asked again soon.
            known = not name or name.strip() in _found
            return [], cfg.unknown_place_cache_seconds if known else int(cfg.failure_ttl_seconds)
        lat, lng = center
    slots = await forecast(lat, lng, f"SPOTX/1.0 (+{settings.site.base_url})", cache_file(settings), cfg)
    return (slots, cfg.browser_cache_seconds) if slots else (None, int(cfg.failure_ttl_seconds))


@router.get("/weather", summary="Forecast slots for a place (events pick their start time's slot)")
async def weather(
    request: Request,
    response: Response,
    lat: Annotated[float | None, Query(ge=-90, le=90)] = None,
    lng: Annotated[float | None, Query(ge=-180, le=180)] = None,
    city: Annotated[str | None, Query(max_length=60, description="A configured city's Hebrew name: its centre")] = None,
) -> dict[str, list[list[Any]]]:
    slots, age = await _place_slots(request.app.state.settings, lat, lng, city)
    if slots is None:
        raise HTTPException(status_code=503, detail="forecast unavailable")
    response.headers["Cache-Control"] = f"public, max-age={age}"
    return {"slots": slots}


MANY_MAX = 60  # places per /weather/many request (a page of cards asks a few dozen cells at most)
_POINT = re.compile(r"^(-?\d{1,2}(?:\.\d+)?),(-?\d{1,3}(?:\.\d+)?)$")


@router.get("/weather/many", summary="Forecast slots for several places in one request (a page of cards)")
async def weather_many(
    request: Request,
    response: Response,
    p: Annotated[list[str], Query(max_length=MANY_MAX, description='Places: "lat,lng" or "city:<name>"')],
) -> dict[str, dict[str, list[list[Any]]]]:
    """One request for every card on a page, not one per cell: a page of 40 cards sent 40 /weather
    requests at once, and the burst got the visitor's address rate limited and banned. A place whose
    forecast is unavailable or unknown answers [] (the card shows none)."""
    settings: Settings = request.app.state.settings
    places: dict[str, tuple[float | None, float | None, str | None]] = {}
    for key in dict.fromkeys(p):
        if key.startswith("city:") and 0 < len(key) - 5 <= 60:
            places[key] = (None, None, key[5:])
        elif (m := _POINT.match(key)) and abs(float(m[1])) <= 90 and abs(float(m[2])) <= 180:
            places[key] = (float(m[1]), float(m[2]), None)
    answers = await asyncio.gather(*(_place_slots(settings, *place) for place in places.values()))
    age = min((a for _, a in answers), default=settings.weather.browser_cache_seconds)
    response.headers["Cache-Control"] = f"public, max-age={age}"
    return {"slots": {key: slots or [] for key, (slots, _) in zip(places, answers, strict=True)}}
