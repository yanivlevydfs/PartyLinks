"""Scraper contract and per-source transport.

Every source owns one subclass of :class:`BaseScraper`, its own settings model and
its own HTTP client instance. Nothing here knows about any specific site; the
only things shared are the retry/rate-limit transport, the resilient listing /
detail helpers and the output model.

Resilience rules implemented here (so every source gets them):
* transient HTTP errors are retried with backoff, honouring ``Retry-After``;
  a concurrency slot is held only while a request is in flight, not while waiting;
* a body that is not the JSON shape a caller expects raises ``ParseError``;
* a listing page or detail item that came back without its data (``ParseError``) is tried once more;
* a failing listing page or detail item is recorded in ``failures`` and skipped -
  it never discards what other pages/items already returned;
* details stream out as they complete, so the service saves progressively and a
  timeout or block keeps everything collected so far;
* ``SourceBlockedError`` (site refuses automated access) stops the source at once
  and cancels in-flight work.
"""

from __future__ import annotations

import asyncio
import logging
import random
import re
import threading
import time
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine, Iterable
from http import HTTPStatus
from typing import Any, ClassVar, Self, TypeVar, cast
from urllib.parse import urlsplit

import httpx
from curl_cffi import CurlHttpVersion
from curl_cffi import requests as curl_requests
from pydantic import BaseModel, ConfigDict, Field, field_validator
from socksio.exceptions import SOCKSError
from tenacity import (
    AsyncRetrying,
    RetryCallState,
    retry_if_exception,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from partylinks.artists import ArtistProfile
from partylinks.config import HttpSettings, get_settings, validate_cron
from partylinks.logs import first_line
from partylinks.models import ScrapedEvent
from partylinks.pace import Pace
from partylinks.parsing import ParseError, cf_emails, to_int
from partylinks.run_priority.levels import Priority

T = TypeVar("T")
R = TypeVar("R")

# "חוגגים", "לחוגג": celebrating. It holds "חוג" (a class), which ~30 sources skip: Makefet's "חוגגים את יום
# המשפחה" and its New Year's show never reached the site (15.12.2026).
_CELEBRATING = re.compile(r"חוגג")


def skipped_title(title: str, words: Iterable[str]) -> bool:
    """Whether a title holds one of ``skip_title_words`` (any case, inside a word too: "קורס" drops "קורסים")."""
    text = _CELEBRATING.sub(" ", title.casefold())
    return any(w.casefold() in text for w in words if w.strip())

# Cloudflare could not get the page from the site's own server (520 unknown, 521 down, 522 / 524 timed out, 523
# unreachable): the site's trouble, mostly gone in a minute, not a refusal (tarbut.events: one 522 after 3,600
# events ended the run, Nov 2026).
# 530: Cloudflare's 1xxx origin errors (us.ogo.events, 21.12.2026: 7 pages at one second, 200 again on the
# same VPN minutes later), never a refusal of our IP.
CLOUDFLARE_ORIGIN = frozenset({520, 521, 522, 523, 524, 530})
RETRYABLE_STATUS = frozenset({408, 425, 429, 500, 502, 503, 504}) | CLOUDFLARE_ORIGIN
THROTTLED = (429, 503)  # a proxied source moves to the next proxy on these


_TEXT_URL = re.compile(r"https?://[^\s\"'<>)\]]+")


def links_to_hosts(texts: Iterable[str | None], hosts: tuple[str, ...]) -> list[str]:
    """The links in ``texts`` to one of ``hosts`` (or a subdomain), once each, in order; trailing punctuation off."""
    found = []
    for text in texts:
        for link in _TEXT_URL.findall(text or ""):
            link = link.rstrip(".,;:!")
            host = (urlsplit(link).hostname or "").lower().removeprefix("www.")
            if any(host == h or host.endswith("." + h) for h in hosts):
                found.append(link)
    return list(dict.fromkeys(found))


def _firewall_code(status: int) -> bool:
    """A status no HTTP spec defines (haifa.muni.il 482, tel-aviv.gov.il 472 / 571): a firewall refusing the IP.
    Not Cloudflare's own codes for an unreachable site: another IP would meet the same."""
    try:
        HTTPStatus(status)
    except ValueError:
        return status >= 400 and status not in CLOUDFLARE_ORIGIN
    return False


class SourceSettings(BaseModel):
    """Settings every source block must provide. Sources extend this model."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    cron: str = Field(..., description="Crontab expression (5 fields) in the app timezone")
    # Per-source overrides of the global `http` block.
    http: dict[str, Any] = Field(default_factory=dict)
    # After a complete, error-free run, hide upcoming events this source no longer lists
    # (cancelled / pulled). Turn off for sources whose listing is not the full catalogue.
    unlist_missing: bool = True
    # Send this source through `http.source_proxy`. On by default: every source goes through it on
    # Railway, where the variable is set; locally it is unset, so requests go direct.
    proxied: bool = True
    # The site only answers Israeli IPs: try `http.israel_proxy` first (see HttpSettings).
    israel_proxy: bool = False
    # Go out only through our Israeli VPN (http.israel_vpn, Railway production): no free proxies, no pool.
    vpn: bool = False
    # Every other route fails on the site (holon.muni.il, Nov 2026): go out through the paid `http.municipal_proxy`
    # first, with the route above kept as the fallback. Unset (local, tests): no change.
    municipal_proxy: bool = False
    # A seasonal / small site with nothing listed now: a run with 0 events is healthy (no retries, no pause).
    may_be_empty: bool = False
    # Titles holding any of these words (case-insensitive) are not events: classes, courses, rentals.
    # Every source has it, applied once in BaseScraper.events(), so a source needs only the config line.
    skip_title_words: list[str] = Field(default_factory=list)
    # Its place in the run queue (partylinks.run_priority); unset: `run_priority.default`.
    run_priority: Priority | None = None

    @field_validator("cron")
    @classmethod
    def _valid_cron(cls, value: str) -> str:
        return validate_cron(value)


class SourceBlockedError(RuntimeError):
    """The site refused automated access (e.g. a bot-protection checkpoint).

    Raised once the proxy pool is used up: a refusal first moves the source to the next proxy
    of ``source_proxy`` (the site may refuse one IP, not the others). The run then stops and is
    recorded as ``blocked``.
    """


class _RefusedByProxyIP(httpx.TransportError):
    """The site refused this proxy's IP; retried on the next proxy of the pool."""


class _Throttled(httpx.TransportError):
    """Throttled on our own IP at the slowest pace; retried on the reserve proxy."""


def _proxy_500(exc: Exception | None) -> bool:
    """The proxy itself answered 500: its exit could not reach the site (evomi), not a dead proxy."""
    return isinstance(exc, httpx.ProxyError) and "500" in str(exc)


_CREDENTIALS = re.compile(r"(\w+://)[^/@\s]+@")


def redact(text: str) -> str:
    """``text`` without a proxy's user and password (``http://user:pass@host`` -> ``http://***@host``)."""
    return _CREDENTIALS.sub(r"\1***@", text)


def proxy_list(value: str | None) -> list[str]:
    """A proxy setting's comma-separated URLs."""
    return [p.strip() for p in (value or "").split(",") if p.strip()]


def _scrub(exc: BaseException) -> None:
    """Take proxy credentials out of an exception and its causes, in place: their text reaches the log and the runs
    table (an HTTP library may echo the proxy URL in its message)."""
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if current.args and isinstance(current.args[0], str) and (clean := redact(current.args[0])) != current.args[0]:
            current.args = (clean, *current.args[1:])
        current = current.__cause__ or current.__context__


# Municipal proxies found down themselves (monotonic time), shared by every source: left alone for
# http.municipal_proxy_dead_seconds. ponytail: in memory, a restart tries it again.
_municipal_dead: dict[str, float] = {}
DIRECT = "direct"  # in a pool: no proxy (a direct source's own route behind the municipal proxy)
_municipal_lock = threading.Lock()


# The proxy's own address does not take the connection: no TCP, no DNS (a TLS failure past the tunnel is the site's).
_UNREACHABLE = re.compile(
    r"refused|getaddrinfo|name or service|nodename|no route|unreachable|errno 111|winerror 1006[01]", re.IGNORECASE
)


def _proxy_down(exc: Exception | None) -> bool:
    """The proxy itself failed, whatever the site: its credentials refused (407), or its address refusing the connection.
    Not its 500 / 502 / 504 or a CONNECT timeout: that one site does not answer it (holon.muni.il: CONNECT 500 after
    10 s on 30.11.2026 ~00:20, kfar-saba 200 at the same minute)."""
    if isinstance(exc, httpx.ProxyError):
        return "407" in str(exc)
    return isinstance(exc, httpx.ConnectError) and bool(_UNREACHABLE.search(str(exc)))


# A connection the municipal proxy cut mid-way (curl 56 "Connection closed abruptly"): now and then on a site it
# reaches (beitberl.ac.il, 3.12.2026: the next GETs through it answered in 0.2 s), so the same proxy goes again,
# a few times a run, before the source leaves it for a route the site may have banned (beitberl's VPN exit).
_CUT = re.compile(r"curl: \(56\)|closed abruptly", re.IGNORECASE)
MUNICIPAL_CUT_RETRIES = 2


def _municipal_alive(proxies: list[str], dead_for: float) -> list[str]:
    now = time.monotonic()
    with _municipal_lock:
        return [p for p in proxies if now - _municipal_dead.get(p, -dead_for) >= dead_for]


def _is_retryable(exc: BaseException) -> bool:
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in RETRYABLE_STATUS
    return isinstance(exc, httpx.TransportError)


def _retry_after(exc: BaseException | None, cap: float | None = None) -> float | None:
    """The Retry-After header's seconds, at most ``cap`` (default: http.max_retry_after_seconds)."""
    if not isinstance(exc, httpx.HTTPStatusError):
        return None
    seconds = to_int(exc.response.headers.get("Retry-After"))
    cap = get_settings().http.max_retry_after_seconds if cap is None else cap
    return min(float(seconds), cap) if seconds is not None and seconds >= 0 else None


async def gather_or_cancel[X](coros: Iterable[Coroutine[Any, Any, X]]) -> list[X]:
    """``asyncio.gather`` that cancels the remaining tasks when one raises."""
    tasks = [asyncio.ensure_future(c) for c in coros]
    try:
        return list(await asyncio.gather(*tasks))
    except BaseException:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise


_feed_cache: dict[str, tuple[float, list[str]]] = {}
# The Israeli proxy that last worked, shared by every `israel_proxy` source (sources run on threads
# of one process): each starts on it and keeps it until it fails to connect, then the next one
# that works becomes the shared one. ponytail: in memory, a restart walks the pool again.
_israel_good: str | None = None
_israel_lock = threading.Lock()  # check-and-set across source threads
# Israeli proxies a source just found dead (monotonic time): the others try them last, not first.
_israel_dead: dict[str, float] = {}


def _israeli_feed(url: str | None, http: HttpSettings) -> list[str]:
    """Proxy URLs from a geonode-style JSON list (``data: [{ip, port, protocols}]``), cached per URL.
    A failed fetch yields nothing: the configured list and `source_proxy` still follow."""
    if not url:
        return []
    cached = _feed_cache.get(url)
    if cached and time.monotonic() - cached[0] < http.israel_proxy_feed_ttl_seconds:
        return cached[1]
    # ponytail: sync fetch in a sync constructor blocks the loop up to 10 s every 30 min; prefetch async if that bites
    try:
        rows = httpx.get(url, timeout=http.israel_proxy_feed_timeout_seconds).raise_for_status().json()["data"]
        # httpx speaks to HTTP(S) and SOCKS5 proxies (socksio); SOCKS4 is skipped.
        scheme = lambda protocols: "http" if {"http", "https"} & set(protocols) else "socks5" if "socks5" in protocols else None
        proxies = [f"{scheme(r.get('protocols', []))}://{r['ip']}:{r['port']}" for r in rows if scheme(r.get("protocols", []))]
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        logging.getLogger(__name__).warning("israel_proxy_feed failed: %s", exc)
        proxies = []
    _feed_cache[url] = (time.monotonic(), proxies)
    return proxies


async def _no_linked_artwork(links: list[str]) -> dict[str, str]:
    """``BaseScraper.linked_artwork`` outside a service run (tests, CLI): nothing stored."""
    return {}


class BaseScraper[S: SourceSettings](ABC):
    name: ClassVar[str]
    settings_model: ClassVar[type[SourceSettings]]
    # Sells only events abroad: a stored event of this source with no country is abroad too.
    abroad_only: ClassVar[bool] = False
    # Hosts whose links in other sources' texts join ``linked_urls`` (an event in no index, linked only in a
    # municipality's or aggregator's description: eventbuzz, Ticket Tailor, Nov 2026).
    link_hosts: ClassVar[tuple[str, ...]] = ()
    # Reads its own upcoming stored events again by id (``own_pages``): a site whose event page address can
    # change under the same event (easytix: an organiser renames the event's handler, Nov 2026).
    reads_own_pages: ClassVar[bool] = False
    # Reads ``linked_urls``: only then does the service load them (other sources' upcoming ticket links, 180k rows
    # read off the whole events table; on every run it timed out under a full queue: happytlv, 5.12.2026).
    reads_linked_urls: ClassVar[bool] = False

    def __init__(self, settings: S, http: HttpSettings, timezone: str) -> None:
        self.settings = settings
        overrides = dict(settings.http)
        # Headers merge with the global ones instead of replacing them.
        overrides["headers"] = {**http.headers, **HttpSettings.model_validate({"headers": overrides.get("headers", {})}).headers}
        # A proxied source starts on the first URL of `source_proxy` and moves to the next when the
        # proxy fails or the site refuses its IP (403 / is_blocked). A per-source proxy wins.
        pool = [p.strip() for p in (http.source_proxy or "").split(",") if p.strip()] if settings.proxied else []
        # The source's name as the proxy user, so the vpn logs say who asked (@source:onecity).
        vpn = (http.israel_vpn if "@" in http.israel_vpn else http.israel_vpn.replace("://", f"://{self.name}@", 1)) if http.israel_vpn else None
        self._fallback_vpn: str | None = None
        if settings.vpn and vpn:  # our own exit and nothing else: no free proxies, no pool
            pool = [vpn]
            # One exit: no probe, and no part in the free proxies' shared "good" one (each source's URL differs).
            self._israeli = set()
        elif settings.israel_proxy:
            israeli = [p.strip() for p in (http.israel_proxy or "").split(",") if p.strip()]
            israeli = list(dict.fromkeys(_israeli_feed(http.israel_proxy_feed, http) + israeli))
            random.shuffle(israeli)  # no known good one yet: walk the free proxies in random order
            now, dead_for = time.monotonic(), http.israel_proxy_dead_seconds
            # The shared working one first, recently dead ones last (stable: the shuffle stays among equals).
            israeli.sort(key=lambda p: (p != _israel_good, now - _israel_dead.get(p, -dead_for) < dead_for))
            pool = israeli + pool
            self._israeli = set(israeli)
        else:
            self._israeli = set()
        self._vpn = settings.vpn and bool(http.israel_vpn)
        if pool and vpn and not self._vpn:
            # Every proxied source ends its pool on our VPN: when the proxies fail (evomi's "500 Internal
            # Server Error": its exit cannot reach the site), the run goes on through our Israeli exit.
            pool.append(vpn)
            self._fallback_vpn = vpn
        # The paid municipal proxy before everything else, the source's own route behind it (where switched on).
        # One found down lately is left out: the source starts on its own route, as without the setting.
        municipal = proxy_list(http.municipal_proxy) if settings.municipal_proxy else []
        self._municipal = set(municipal)
        own_route = bool(pool)
        if alive := _municipal_alive(municipal, http.municipal_proxy_dead_seconds):
            # A direct source (proxied: false, no VPN) falls back to its direct connection.
            pool = [*alive, *((p for p in pool if p not in self._municipal) if pool else [DIRECT])]
        self._spare_proxies = pool[1:] if pool and "proxy" not in overrides else []
        # Direct by choice (proxied: false), with the proxy kept in reserve for when the site rations our IP.
        self._reserve = [] if own_route or alive or "proxy" in overrides else [p.strip() for p in (http.source_proxy or "").split(",") if p.strip()]
        # The shared source proxy's URLs: a bot check met through one of them sends the run direct (_to_direct).
        self._source_proxies = set(proxy_list(http.source_proxy))
        self._proxy = overrides.get("proxy") or (pool[0] if pool else None)  # the client's current proxy
        self._pool_size = 1 + len(self._spare_proxies)
        if pool:
            overrides.setdefault("proxy", pool[0])
        self.http = HttpSettings.model_validate(http.model_dump() | overrides)
        self.timezone = timezone
        self.log = logging.getLogger(f"partylinks.scrapers.{self.name}")
        # Credentials stay out of the log: only the proxy's host.
        self.log.debug("via %s", self.http.proxy.rpartition("@")[2] if self.http.proxy else "direct connection (no proxy)")
        self.failures: list[str] = []
        # Artists the site curates (photo, type, links); the service saves them to the artist book.
        self.artist_profiles: list[ArtistProfile] = []
        # Profiles this source already saved, by casefolded name (filled by the service), so a
        # catalog that needs a request per artist only fetches the new ones.
        self.known_artists: dict[str, ArtistProfile] = {}
        # Venues the site curates (logo, about; venue_profiles); the service saves them.
        self.venue_profiles: list[Any] = []
        # Artwork URLs already stored per source_event_id (filled by the service before a run),
        # so a source that needs an extra request per event for artwork can skip known events.
        self.known_images: dict[str, list[str]] = {}
        # Ticket links that other sources' upcoming events point to (extra.purchase_url; filled by the
        # service when ``reads_linked_urls``), so a site whose list hides some events (private ones) can still read
        # those pages.
        self.linked_urls: list[str] = []
        # This source's upcoming stored events, source_event_id -> stored url (filled by the service when
        # ``reads_own_pages``).
        self.own_pages: dict[str, str] = {}
        # Ids of events already read since the interrupted run(s) this run follows (set by the service). A
        # source with one request per event may skip those pages: the service counts them as still listed.
        self.fresh_ids: frozenset[str] = frozenset()
        self.fresh_skipped = 0  # how many it skipped: still listed, so they count as found (run health)
        # Whether an event will be kept (e.g. it is in the target city). Set by the service; a
        # source spends extra per-event requests (artwork) only on events that pass it.
        self.wanted: Callable[[ScrapedEvent], bool] = lambda event: True
        # The stored first picture of other sources' upcoming events at these pages (their own page or ticket
        # link), by dedup.page_key (set by the service): a source that fetches a linked page only for its
        # artwork asks here first (gototlv: chillz answered its fetches 429, Nov 2026).
        self.linked_artwork: Callable[[list[str]], Awaitable[dict[str, str]]] = _no_linked_artwork
        # Called on every answer from the site (set by the service): a run still getting answers is not
        # stuck, though a slowed-down one may read for minutes without yielding an event (pace.py).
        self.progress: Callable[[], None] = lambda: None
        self._client: httpx.AsyncClient | None = None
        self._retired_clients: list[httpx.AsyncClient] = []  # replaced after a proxy failure; closed at exit
        self._pace = Pace(self.http.concurrency, self.http.request_delay_seconds, self.http.pace, self.log)
        self._probe: asyncio.Task[None] | None = None  # the Israeli pool's one parallel check (see _probe_israeli)
        self._reached = False  # the site answered at least once this run (any status), on whatever route
        self._municipal_cuts = 0  # connections the municipal proxy cut this run, tried on it again (_CUT)
        self._backoff = wait_exponential(multiplier=self.http.backoff_seconds, max=self.http.backoff_max_seconds)
        self._source_http = http  # the global block, for a sibling on another route (via_municipal_proxy)
        self._siblings: list[BaseScraper[S]] = []  # opened by via_municipal_proxy, closed with this one

    def via_municipal_proxy(self) -> Self | None:
        """This source again, on the municipal proxy first and its own route behind it, for the few sites of a
        multi-site source that need it (munievents' ``sites``): its own client, pace and proxy state, open at once
        and closed with this one. None when ``http.municipal_proxy`` is unset: the caller stays on its own route."""
        http = self._source_http
        if not _municipal_alive(proxy_list(http.municipal_proxy), http.municipal_proxy_dead_seconds):
            return None  # unset, or down lately: the own route
        settings = cast(Any, self.settings.model_copy(update={"municipal_proxy": True}))
        sibling = type(self)(settings, http, self.timezone)
        sibling.progress = lambda: self.progress()
        sibling._client = sibling._new_client(sibling.http.proxy)
        self._siblings.append(sibling)
        return sibling

    # ----------------------------------------------------------------- lifecycle
    async def __aenter__(self) -> Self:
        self._client = self._new_client(self.http.proxy)
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        for sibling in self._siblings:
            await sibling.__aexit__(*exc_info)
        for client in [*self._retired_clients, self._client]:
            if client is not None:
                await client.aclose()
        self._client, self._retired_clients, self._siblings = None, [], []

    def _new_client(self, proxy: str | None) -> httpx.AsyncClient:
        proxy = None if proxy == DIRECT else proxy
        impersonate, connect = self.http.impersonate, min(self.http.connect_timeout_seconds, self.http.timeout_seconds)
        # On the municipal proxy a site that never answers gives way to the source's own route soon (ReadTimeout).
        read = self.http.timeout_seconds
        if proxy in self._municipal:
            read = min(read, self.http.municipal_proxy_timeout_seconds)
        return httpx.AsyncClient(
            # A dead proxy fails on connect: give up on it in 10 s instead of the full timeout, so a
            # pool of free proxies is walked in minutes. Reads keep the full timeout.
            timeout=httpx.Timeout(read, connect=connect),
            follow_redirects=True,
            event_hooks={"response": [_one_location]},
            proxy=None if impersonate else proxy,
            transport=_ImpersonatingTransport(impersonate, proxy, (connect, read)) if impersonate else None,
            headers={
                **({} if impersonate else {"User-Agent": self.http.user_agent}),
                "Accept-Language": self.http.accept_language,
                **self.default_headers(),
                **self.http.headers,
            },
        )

    def _next_proxy(self, failed: httpx.AsyncClient, exc: Exception | None) -> bool:
        """Move to the next proxy of the pool, once per failed client (parallel requests share it).
        True when the request should go again: on a new proxy, or one a parallel request just switched to."""
        if failed is not self._client:
            return True
        if self._proxy in self._municipal and self._municipal_cuts < MUNICIPAL_CUT_RETRIES and _CUT.search(str(exc or "")):
            self._municipal_cuts += 1
            self.log.info("municipal proxy cut the connection (%d/%d): trying it again", self._municipal_cuts, MUNICIPAL_CUT_RETRIES)
            return True
        global _israel_good
        if exc is not None and self._proxy in self._municipal and _proxy_down(exc):
            self._municipal_down(self._proxy, exc)
        with _israel_lock:
            if exc is not None and self._proxy is not None and self._proxy in self._israeli:
                _israel_dead[self._proxy] = time.monotonic()  # fails to connect: the others skip it
                if self._proxy == _israel_good:
                    _israel_good = None  # dead: the next Israeli proxy that works takes over
            good, now, dead = _israel_good, time.monotonic(), dict(_israel_dead)
        if not self._spare_proxies:
            return False
        # Another source already found a working one: go straight to it; else the first not found dead lately.
        dead_for = self.http.israel_proxy_dead_seconds
        alive = [p for p in self._spare_proxies if now - dead.get(p, -dead_for) >= dead_for]
        proxy = good if good in self._spare_proxies else (alive or self._spare_proxies)[0]
        if self._fallback_vpn in self._spare_proxies and _proxy_500(exc) and self._proxy not in self._municipal:
            proxy = self._fallback_vpn  # the next exit of the same provider meets the same wall: straight to the VPN
        self._spare_proxies.remove(proxy)
        why = f"{type(exc).__name__}: {redact(first_line(exc))[:160]}" if exc else "refused by the site"
        # The municipal proxy down is said once (_municipal_down); leaving a dead one is no news.
        dead_for = self.http.municipal_proxy_dead_seconds
        quiet = self._proxy in self._municipal and (exc is None or _proxy_down(exc)) and not _municipal_alive([self._proxy], dead_for)
        say = self.log.debug if quiet else self.log.warning
        say("proxy failed (%s): switching to %s", why, proxy.rpartition("@")[2])
        self._retired_clients.append(failed)
        self._client, self._proxy = self._new_client(proxy), proxy
        return True

    def _municipal_down(self, proxy: str, exc: Exception) -> None:
        """Mark the municipal proxy down for every source, with one WARNING (the first to find it)."""
        with _municipal_lock:
            now, dead_for = time.monotonic(), self.http.municipal_proxy_dead_seconds
            fresh = now - _municipal_dead.get(proxy, -dead_for) >= dead_for
            _municipal_dead[proxy] = now
        if fresh:
            self.log.warning(
                "municipal proxy %s is down (%s: %s): every source uses its own route for %d min",
                proxy.rpartition("@")[2], type(exc).__name__, redact(first_line(exc))[:120], dead_for // 60,
            )

    def _to_reserve(self, failed: httpx.AsyncClient) -> None:
        """Leave our own IP for the reserve proxy, at the configured pace again (a new IP, a new ration)."""
        if failed is not self._client:
            return  # a parallel request already moved
        proxy, self._spare_proxies, self._reserve = self._reserve[0], self._reserve[1:], []
        self.log.warning("throttled at the slowest pace on our own IP: switching to %s", proxy.rpartition("@")[2])
        self._retired_clients.append(failed)
        self._client, self._proxy = self._new_client(proxy), proxy
        self._pace = Pace(self.http.concurrency, self.http.request_delay_seconds, self.http.pace, self.log)

    def _proxy_challenged(self, response: httpx.Response) -> bool:
        """A host's bot check on the source proxy's IP (http.proxy_challenge_markers), in place of the page."""
        if self._proxy not in self._source_proxies or len(response.content) > self.http.proxy_challenge_max_bytes:
            return False
        text = response.text
        return any(marker in text for marker in self.http.proxy_challenge_markers)

    def _to_direct(self, failed: httpx.AsyncClient) -> None:
        """Leave the source proxy for our own IP for the rest of the run, with no way back to the proxy. Our VPN stays
        behind it, as it stood at the end of the pool: tiktik's Store API refuses the proxy and Railway's IP alike
        (Cloudflare 403) and answers only the VPN (5.12.2026)."""
        if failed is not self._client:
            return  # a parallel request already moved
        self.log.warning("the site's host answers the source proxy with a bot check: going on direct")
        self._retired_clients.append(failed)
        self._client, self._proxy = self._new_client(DIRECT), DIRECT
        self._spare_proxies = [self._fallback_vpn] if self._fallback_vpn else []
        self._reserve = []
        self._pace = Pace(self.http.concurrency, self.http.request_delay_seconds, self.http.pace, self.log)

    @property
    def working_http(self) -> HttpSettings:
        """``http`` on the proxy the run ended on. ``http.proxy`` stays the pool's first entry, which for an
        Israeli pool is a random free proxy, mostly dead: artwork downloaded through it all failed."""
        proxy = self._proxy or self.http.proxy
        return self.http.model_copy(update={"proxy": None if proxy == DIRECT else proxy})

    def is_blocked(self, response: httpx.Response) -> bool:
        """Sources override this to recognise their site's access-denied responses."""
        return False

    def is_gone(self, response: httpx.Response) -> bool:
        """Sources override this for a page the site deleted but answers with a refusal (Eventer: 403):
        not a block, so no move to the next proxy; the request fails once, as a 404 would."""
        return False

    def default_headers(self) -> dict[str, str]:
        """Extra headers for this source's client (e.g. Origin/Referer)."""
        return {}

    @abstractmethod
    def scrape(self) -> AsyncIterator[ScrapedEvent]:
        """Yield every event currently listed by the source, following all pagination."""

    async def events(self) -> AsyncIterator[ScrapedEvent]:
        """``scrape()`` without the titles ``skip_title_words`` names: what a run stores and checks."""
        async for event in self.scrape():
            if not skipped_title(event.title, self.settings.skip_title_words):
                yield event

    # ----------------------------------------------------------------- transport
    def _wait(self, state: RetryCallState) -> float:
        """Server-requested Retry-After when given, otherwise exponential backoff."""
        retry_after = _retry_after(state.outcome.exception() if state.outcome else None, self.http.max_retry_after_seconds)
        return retry_after if retry_after is not None else self._backoff(state)

    async def request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        try:
            return await self._request_routed(method, url, **kwargs)
        except Exception as exc:
            _scrub(exc)  # no proxy credentials in what the scraper logs or the run records
            raise

    async def _request_routed(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        try:
            return await self._request(method, url, **kwargs)
        except _RefusedByProxyIP as exc:
            raise SourceBlockedError(f"{self.name}: access denied by the site on every proxy ({exc})") from exc
        except (httpx.ProxyError, httpx.ConnectError, httpx.ConnectTimeout) as exc:
            # An Israeli-only site, every Israeli proxy dead, and what is left (evomi's US exits: "500", our
            # VPN, whose CyberGhost IPs it drops: "502") never got through: blocked, not a crash (holon, Nov 2026).
            # Once the site has answered, a failed page stays the plain error the scraper may skip.
            if self._israeli and self._proxy not in self._israeli and not self._reached:
                raise SourceBlockedError(
                    f"{self.name}: no Israeli proxy answers, and the other routes cannot reach the site ({type(exc).__name__}: {redact(first_line(exc))[:120]})"
                ) from exc
            raise

    async def _probe_israeli(self, url: str) -> None:
        """Try every Israeli proxy of the pool at once on the source's first URL, and keep only those that
        answer (any status: a refusal is the site's, not the proxy's). Walked one by one, a pool of dead
        free proxies took the whole 30-min run; in parallel it takes ``http.israel_proxy_probe_seconds``. None answers: the
        source goes on with the rest of its pool, or stops. The whole list each time, the ones found dead
        lately too: free proxies come back, and a parallel check costs the same for 1 or 100."""
        global _israel_good
        current = [p for p in [self._proxy, *self._spare_proxies] if p]
        candidates = [p for p in current if p in self._israeli]

        # Over HTTPS, the certificate checked (the clients' default): a free proxy that intercepts TLS
        # fails here, not later on every request with CERTIFICATE_VERIFY_FAILED.
        https = str(httpx.URL(url).copy_with(scheme="https"))

        async def answers(proxy: str) -> bool:
            client = self._new_client(proxy)
            try:
                async with asyncio.timeout(self.http.israel_proxy_probe_seconds), client.stream("GET", https):
                    return True  # the headers came back: enough, a big page is not read through a slow proxy
            except Exception:  # noqa: BLE001 - whatever breaks, this proxy is no use
                return False
            finally:
                await client.aclose()

        alive = {p for p, ok in zip(candidates, await asyncio.gather(*map(answers, candidates)), strict=True) if ok}
        with _israel_lock:  # nothing marked dead here: one slow answer is no reason to skip a proxy later
            if _israel_good not in alive:
                _israel_good = None
        rest = [p for p in current if p not in self._israeli]
        pool = sorted(alive, key=lambda p: p != _israel_good) + rest
        self.log.debug("Israeli proxies: %d of %d answer", len(alive), len(self._israeli))
        if not pool:
            raise SourceBlockedError(f"{self.name}: no Israeli proxy answers ({len(self._israeli)} tried)")
        if pool[0] != self._proxy:
            if self._client is not None:
                self._retired_clients.append(self._client)
            self._client, self._proxy = self._new_client(pool[0]), pool[0]
        self._spare_proxies = pool[1:]

    def _off_a_dead_municipal(self) -> None:
        """Still on the municipal proxy another request or source found down: on to the own route, quietly."""
        dead = self._proxy in self._municipal and not _municipal_alive([self._proxy], self.http.municipal_proxy_dead_seconds)
        if dead and self._client is not None:
            self._next_proxy(self._client, None)

    async def _israeli_checked(self, url: str) -> None:
        """On the shared working proxy (another source found it): no check. None yet, or it died: find the next
        one that works, across the whole list at once. On the municipal proxy: none either, it goes first; the
        check runs on the attempt that left it for the free proxies (walked one by one, they took the run)."""
        if self._israeli and self._client is not None and self._proxy not in self._municipal:
            if self._probe is None and (_israel_good is None or self._proxy != _israel_good):
                self._probe = asyncio.ensure_future(self._probe_israeli(url))
            if self._probe is not None:
                await asyncio.shield(self._probe)  # parallel requests wait for the one check

    async def _request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        global _israel_good
        # The usual retries, plus one for each move to another proxy of the pool: a site that refuses
        # one proxy IP gets the next one, but a plain timeout is not retried pool-size times over.
        switches = [0]

        def stop(state: RetryCallState) -> bool:
            return state.attempt_number >= self.http.max_retries + 1 + switches[0]

        async for attempt in AsyncRetrying(
            stop=stop,
            wait=self._wait,
            retry=retry_if_exception(_is_retryable),
            reraise=True,
        ):
            with attempt:
                self._off_a_dead_municipal()
                await self._israeli_checked(url)
                async with self._pace:  # a slot and the pause, per attempt, never while backing off
                    client = self._client
                    if client is None:
                        raise RuntimeError(f"{type(self).__name__} must be used as an async context manager")
                    try:
                        response = await client.request(method, url, **kwargs)
                    except (httpx.ProxyError, httpx.ConnectError, httpx.ConnectTimeout) as exc:
                        switches[0] += self._next_proxy(client, exc)  # retried on the next proxy (a TransportError)
                        raise
                    except (httpx.RemoteProtocolError, httpx.ReadError) as exc:  # cut off mid-answer: a free proxy, mostly
                        if self._proxy is not None:
                            switches[0] += self._next_proxy(client, exc)
                        raise
                    except httpx.ReadTimeout as exc:  # the site behind the municipal proxy never answers: the own route
                        if self._proxy in self._municipal:
                            switches[0] += self._next_proxy(client, exc)
                        raise
                    except SOCKSError as exc:  # a broken SOCKS proxy ("Malformed reply"): httpx lets it through raw
                        switches[0] += self._next_proxy(client, exc)
                        raise httpx.ProxyError(f"SOCKS: {exc}") from exc
                self._reached = True
                self.progress()
                if self._proxy_challenged(response):
                    self._to_direct(client)
                    switches[0] += 1
                    raise _RefusedByProxyIP("a bot check via the source proxy")
                if response.status_code in THROTTLED:
                    self._pace.throttled()
                    if self._reserve and self._pace.slowest and self.http.pace.proxy_when_slowest:
                        self._to_reserve(client)
                        switches[0] += 1
                        raise _Throttled(f"{response.status_code} on our own IP at the slowest pace")
                else:
                    self._pace.answered()
                # Refused (403) or throttled (429 / 503: the site rations this IP): the next proxy, while
                # the pool lasts; then the usual backoff retries on the last one.
                refused = response.status_code in (403, *THROTTLED) or _firewall_code(response.status_code)
                refused = refused and not self.is_gone(response)
                if (self.is_blocked(response) or refused) and self._next_proxy(client, None):
                    switches[0] += 1
                    raise _RefusedByProxyIP(f"{response.status_code} via this proxy")
                if self.is_blocked(response):
                    raise SourceBlockedError(f"{self.name}: access denied by the site ({response.status_code})")
                if self._vpn and refused and response.status_code not in THROTTLED:
                    raise SourceBlockedError(f"{self.name}: the site refuses our Israeli VPN ({response.status_code})")
                # An Israeli-only site refusing the fallback proxy: the cause is the dead Israeli pool, not the site.
                if refused and self._israeli and self._proxy not in self._israeli:
                    raise SourceBlockedError(f"{self.name}: no Israeli proxy answers; the site refuses the other proxies ({response.status_code})")
                response.raise_for_status()
                if self._proxy is not None and self._proxy in self._israeli and _israel_good != self._proxy:
                    with _israel_lock:
                        _israel_good = self._proxy  # works: every Israeli-proxy source uses it from now on
                        _israel_dead.pop(self._proxy, None)
                # Every source alike: Cloudflare's "[email protected]" becomes the real address. Read once,
                # before any scraper reads .text / .json(), so set on the body httpx decodes them from.
                if (body := cf_emails(response.content)) is not response.content:
                    response._content = body
                return response
        raise AssertionError("unreachable: the last attempt returns or raises (reraise=True)")

    async def get_json(self, url: str, *, expect: Any = None, **kwargs: Any) -> Any:
        return _json(await self.request("GET", url, **kwargs), expect)

    async def wp_rows(
        self, url: str, per_page: int, params: dict[str, Any] | None = None, max_pages: int = 500
    ) -> list[Any]:
        """Every page of a WordPress REST listing (``/wp-json/wp/v2/<type>``), up to ``X-WP-TotalPages``. A page
        past the last is a 400 (``rest_post_invalid_page_number``), not an empty list: a loop that stopped only on
        a short page failed the run whenever the count was a multiple of ``per_page`` (namaltlv, namalyafo,
        1.12.2026). A 400 after the first page still ends the listing (a header some proxies drop)."""
        rows: list[Any] = []
        for page in range(1, max_pages + 1):
            try:
                response = await self.request("GET", url, params={**(params or {}), "per_page": per_page, "page": page})
            except httpx.HTTPStatusError as exc:
                if page > 1 and exc.response.status_code == 400:
                    break
                raise
            batch = _json(response, list)
            rows += batch
            pages = to_int(response.headers.get("X-WP-TotalPages"))
            if len(batch) < per_page or (pages is not None and page >= pages):
                break
        return rows

    async def post_json(self, url: str, *, expect: type | None = None, **kwargs: Any) -> Any:
        return _json(await self.request("POST", url, **kwargs), expect)

    async def get_text(self, url: str, **kwargs: Any) -> str:
        return (await self.request("GET", url, **kwargs)).text

    async def again_on_parse_error(self, call: Callable[[], Awaitable[T]]) -> T:
        """``call()``, and once more after the backoff when its page came back without the data
        (ParseError): a site answering 200 with a half-built page mid-publish or mid-deploy.
        HTTP errors are already retried by ``request``."""
        async for attempt in AsyncRetrying(
            stop=stop_after_attempt(self.http.parse_error_attempts), wait=self._backoff, retry=retry_if_exception_type(ParseError), reraise=True
        ):
            with attempt:
                return await call()
        raise AssertionError("unreachable: the last attempt returns or raises (reraise=True)")

    # ----------------------------------------------------------------- failure log
    def record_failure(self, what: str, exc: BaseException) -> None:
        """Record one skipped item. Not while shutting down: a deploy closes the thread pools and every
        item left fails alike ("cannot schedule new futures after shutdown", 120 lines): the run stops."""
        # The same at shutdown when the run's HTTP client is already closed (posh, 2026-11-15), or already gone:
        # items still in flight after the run ended as interrupted (eventbrite, posh at a deploy, 2026-11-25).
        shutdown = ("cannot schedule new futures", "client has been closed", "must be used as an async context manager")
        if isinstance(exc, RuntimeError) and any(text in str(exc) for text in shutdown):
            raise exc
        if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in (404, 410):
            # The site removed that page (a stale sitemap entry, a cancelled show): not a scraper fault, so not a
            # partial run (leaan event 8419 made every run partial, Nov 2026). A source whose listing 404s still fails.
            self.log.debug("gone %s: %d", what, exc.response.status_code)
            return
        message = redact(f"{what}: {type(exc).__name__}: {first_line(exc)}")[:500]
        self.failures.append(message)
        self.log.warning("skipped %s", message)

    async def optional(self, what: str, call: Awaitable[T]) -> T | None:
        """Secondary data (tickets, details): on failure record it and return None, so the
        item is still saved with what its primary data provides."""
        try:
            return await call
        except SourceBlockedError:
            raise
        except Exception as exc:  # noqa: BLE001 - degrade instead of dropping the item
            self.record_failure(what, exc)
            return None

    # ----------------------------------------------------------------- listings
    async def paginate(
        self,
        fetch_page: Callable[[int], Awaitable[tuple[list[T], int | str | None]]],  # total as given (to_int)
        page_size: int,
        max_pages: int,
    ) -> list[T]:
        """Collect every page of a listing ("load more"), fetching pages in parallel.

        ``fetch_page(index)`` returns ``(items, total)``; ``total`` may be None. With a
        known total all remaining pages are requested at once; otherwise windows of
        ``concurrency`` pages are fetched until a short page marks the end. A failing
        page (after retries) is recorded and skipped; the first page must succeed.
        """

        async def page(index: int) -> tuple[list[T], int | None, bool]:
            try:
                batch, total = await self.again_on_parse_error(lambda: fetch_page(index))
                return list(batch or []), to_int(total), True
            except SourceBlockedError:
                raise
            except Exception as exc:  # noqa: BLE001 - one bad page never discards the others
                self.record_failure(f"listing page {index}", exc)
                return [], None, False

        first, total = await fetch_page(0)
        items = list(first or [])
        total = to_int(total)
        # A short first page ends the listing, unless the source says there are more: viagogo hides
        # some events from each page of 20 (19, 18, 17...) and still has 114 over six pages.
        if len(items) < page_size and (total is None or total <= len(items)):
            return items

        if total is not None:
            needed = -(-total // page_size)
            if needed > max_pages:
                self.log.warning("listing truncated at max_pages=%d (%d items reported)", max_pages, total)
            for batch, _, _ in await gather_or_cancel(page(i) for i in range(1, min(needed, max_pages))):
                items.extend(batch)
            return items

        window = self.http.concurrency
        for start in range(1, max_pages, window):
            pages = await gather_or_cancel(page(i) for i in range(start, min(start + window, max_pages)))
            for batch, _, _ in pages:
                items.extend(batch)
            succeeded = [batch for batch, _, ok in pages if ok]
            if not succeeded or any(len(batch) < page_size for batch in succeeded):
                return items
        self.log.warning("listing truncated at max_pages=%d", max_pages)
        return items

    # ----------------------------------------------------------------- details
    async def stream_isolated(
        self, items: Iterable[T], fn: Callable[[T], Awaitable[R | None]], label: Callable[[T], str]
    ) -> AsyncIterator[R]:
        """Run ``fn`` over ``items`` concurrently and yield results as they complete.

        An item whose page lacked its data is tried once more; one still failing is recorded and
        skipped. Results are yielded immediately so they are saved progressively. ``SourceBlockedError`` cancels the rest.
        """

        async def guarded(item: T) -> R | None:
            try:
                return await self.again_on_parse_error(lambda: fn(item))
            except SourceBlockedError:
                raise
            except Exception as exc:  # noqa: BLE001 - isolate per-item failures
                try:
                    name = label(item)
                except Exception:  # noqa: BLE001 - a bad item must not break its own error report
                    name = repr(item)[:80]
                self.record_failure(name, exc)
                return None

        tasks = [asyncio.ensure_future(guarded(item)) for item in items]
        try:
            for next_done in asyncio.as_completed(tasks):
                result = await next_done
                if result is not None:
                    yield result
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)


class _ImpersonatingTransport(httpx.AsyncBaseTransport):
    """httpx transport that sends through curl_cffi as a real browser (TLS fingerprint, HTTP/2,
    header order), so retries, proxy failover and parsing stay the same for every source."""

    # curl_cffi sets the browser's own; the body arrives already decompressed. "cookie": the session keeps its own jar
    # (every Set-Cookie comes back through it), and httpx's copy of the same cookies sent beside it made an F5 firewall
    # cut every request after the first ("curl: (56) Connection closed abruptly": Beit Berl, 2-5.12.2026).
    _DROP_REQUEST = frozenset({"user-agent", "accept-encoding", "connection", "host", "content-length", "cookie"})
    _DROP_RESPONSE = frozenset({"content-encoding", "content-length", "transfer-encoding"})

    def __init__(self, impersonate: str, proxy: str | None, timeout: tuple[float, float]) -> None:
        self._session = curl_requests.AsyncSession(
            impersonate=cast(curl_requests.BrowserTypeLiteral, impersonate), proxy=proxy, timeout=timeout
        )

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        headers = {k: v for k, v in request.headers.items() if k.lower() not in self._DROP_REQUEST}
        body = await request.aread() or None
        try:
            r = await self._session.request(
                cast(curl_requests.session.HttpMethod, request.method), str(request.url),
                headers=headers, data=body, allow_redirects=False,
            )
            # A 1xx ("103 Early Hints", Chillz via the proxy) handed over as the final answer: ask again
            # over HTTP/1.1, where the real status comes through.
            if r.status_code < 200:
                r = await self._session.request(
                    cast(curl_requests.session.HttpMethod, request.method), str(request.url),
                    headers=headers, data=body, allow_redirects=False, http_version=CurlHttpVersion.V1_1,
                )
        except curl_requests.RequestsError as exc:
            # Connect/timeout/proxy failures alike: a ConnectError is retried and moves to the next proxy.
            raise httpx.ConnectError(str(exc), request=request) from exc
        if r.status_code < 200:
            raise httpx.ConnectError(f"{r.status_code} informational answer only", request=request)
        # A value in UTF-8 passes as bytes: httpx encodes str values as ASCII, and a Hebrew one (wineroute's
        # "x-cache-key: ...product-category/ארועים/", 13.12.2026) failed every request.
        kept = [(k, v if v.isascii() else v.encode()) for k, v in r.headers.multi_items()
                if v is not None and k.lower() not in self._DROP_RESPONSE]
        return httpx.Response(r.status_code, headers=kept, content=r.content, request=request)

    async def aclose(self) -> None:
        await self._session.close()


async def _one_location(response: httpx.Response) -> None:
    """A redirect sent with its Location twice (OGO's uncached 308s): httpx would join them into
    "a, a" and follow that to a 404. Keep the first."""
    if len(locations := response.headers.get_list("location")) > 1:
        response.headers["location"] = locations[0]


def _json(response: httpx.Response, expect: Any) -> Any:
    """Decoded JSON body; a non-JSON body (HTML error page with 200) or wrong shape -> ParseError."""
    try:
        payload = response.json()
    except ValueError as exc:
        content_type = response.headers.get("content-type", "?")
        raise ParseError(f"{response.request.url}: expected JSON, got {content_type}") from exc
    if expect is not None and not isinstance(payload, expect):
        wanted = getattr(expect, "__name__", str(expect))  # "dict | str" has no __name__
        raise ParseError(f"{response.request.url}: expected {wanted}, got {type(payload).__name__}")
    return payload
