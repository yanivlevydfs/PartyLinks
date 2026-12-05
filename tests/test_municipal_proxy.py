"""The paid municipal proxy (http.municipal_proxy): first for the sources and munievents sites that opt in, their own
route behind it, never used by anything else, its credentials never in a log line or an error."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Iterator
from typing import Any

import httpx
import pytest

from partylinks.config import HttpSettings
from partylinks.scrapers import base
from partylinks.scrapers.base import BaseScraper, SourceSettings, redact
from partylinks.scrapers.munievents import MuniEventsScraper, MuniEventsSettings, MuniSite

# A fake proxy: the real one is a secret, set on Railway only.
MUNI = "http://muniuser:munipass@muni.example:3128"
VPN_HOST = "vpn:8888"
CRON = "0 * * * *"


class _Probe(BaseScraper[SourceSettings]):
    name = "probe"
    settings_model = SourceSettings

    async def scrape(self):  # type: ignore[override]
        if False:
            yield


@pytest.fixture(autouse=True)
def _fresh_state() -> Iterator[None]:
    base._municipal_dead.clear()
    base._israel_good, base._israel_dead = None, {}
    yield
    base._municipal_dead.clear()
    base._israel_good, base._israel_dead = None, {}


def http_with(**extra: Any) -> HttpSettings:
    defaults: dict[str, Any] = {"request_delay_seconds": 0, "backoff_seconds": 0, "max_retries": 1}
    return HttpSettings(**(defaults | extra))


def routed(
    scraper: BaseScraper[Any], answer: Callable[[str | None, httpx.Request], httpx.Response]
) -> list[str | None]:
    """Every client the scraper opens answers through ``answer(proxy, request)``; returns the proxies asked, in order."""
    asked: list[str | None] = []

    def client(proxy: str | None) -> httpx.AsyncClient:
        def handler(request: httpx.Request) -> httpx.Response:
            asked.append(proxy)
            return answer(proxy, request)

        return httpx.AsyncClient(transport=httpx.MockTransport(handler))

    scraper._new_client = client  # type: ignore[method-assign]
    return asked


def get(scraper: BaseScraper[Any], pages: int = 1) -> list[int]:
    async def run() -> list[int]:
        async with scraper:
            return [(await scraper.request("GET", "https://www.holon.muni.il/")).status_code for _ in range(pages)]

    return asyncio.run(run())


# ------------------------------------------------------------------ routing order
def test_the_municipal_proxy_goes_first_and_the_own_route_stays_behind_it() -> None:
    http = http_with(
        municipal_proxy=MUNI, source_proxy="http://pool:1", israel_proxy="http://il1:1", israel_vpn="http://vpn:8888"
    )
    holon = _Probe(SourceSettings(cron=CRON, israel_proxy=True, municipal_proxy=True), http, "UTC")
    vpn = f"http://probe@{VPN_HOST}"
    assert holon.http.proxy == MUNI and holon._spare_proxies == ["http://il1:1", "http://pool:1", vpn]
    vpn_only = _Probe(SourceSettings(cron=CRON, vpn=True, municipal_proxy=True), http, "UTC")
    assert vpn_only.http.proxy == MUNI and vpn_only._spare_proxies == [vpn]
    direct = _Probe(SourceSettings(cron=CRON, proxied=False, municipal_proxy=True), http, "UTC")
    assert direct.http.proxy == MUNI and direct._spare_proxies == [base.DIRECT]  # its direct connection behind it


def test_no_setting_or_no_switch_is_exactly_the_route_of_today() -> None:
    plain = http_with(source_proxy="http://pool:1", israel_proxy="http://il1:1", israel_vpn="http://vpn:8888")
    for settings in (
        SourceSettings(cron=CRON, israel_proxy=True),
        SourceSettings(cron=CRON, vpn=True),
        SourceSettings(cron=CRON),
        SourceSettings(cron=CRON, proxied=False),
    ):
        today = _Probe(settings, plain, "UTC")
        unset = _Probe(settings.model_copy(update={"municipal_proxy": True}), plain, "UTC")  # setting empty (local)
        off = _Probe(settings, plain.model_copy(update={"municipal_proxy": MUNI}), "UTC")  # source not switched on
        for other in (unset, off):
            assert (other.http.proxy, other._spare_proxies, other._reserve) == (
                today.http.proxy,
                today._spare_proxies,
                today._reserve,
            )
            assert other.http.timeout_seconds == today.http.timeout_seconds
    assert _Probe(SourceSettings(cron=CRON), plain, "UTC").via_municipal_proxy() is None


def test_a_site_reached_through_the_municipal_proxy_uses_no_other_route() -> None:
    http = http_with(municipal_proxy=MUNI, israel_vpn="http://vpn:8888")
    scraper = _Probe(SourceSettings(cron=CRON, vpn=True, municipal_proxy=True), http, "UTC")
    asked = routed(scraper, lambda proxy, request: httpx.Response(200))
    assert get(scraper, 3) == [200, 200, 200] and asked == [MUNI] * 3


def test_on_the_municipal_proxy_the_free_israeli_list_is_not_checked_until_it_is_left() -> None:
    http = http_with(municipal_proxy=MUNI, israel_proxy="http://il1:1, http://il2:2", max_retries=0)
    scraper = _Probe(SourceSettings(cron=CRON, israel_proxy=True, municipal_proxy=True), http, "UTC")

    def answer(proxy: str | None, request: httpx.Request) -> httpx.Response:
        if proxy == MUNI:
            raise httpx.ConnectTimeout("CONNECT timed out", request=request)
        return httpx.Response(200)

    asked = routed(scraper, answer)
    probes: list[str] = []

    async def probe(url: str) -> None:
        probes.append(url)

    scraper._probe_israeli = probe  # type: ignore[method-assign]
    assert get(scraper) == [200]
    assert asked[0] == MUNI and asked[1] in {"http://il1:1", "http://il2:2"}
    assert len(probes) == 1  # once, on the attempt that left the municipal proxy for the free ones


# ------------------------------------------------------------------ a dead site behind the proxy
@pytest.mark.parametrize(
    "failure",
    [
        httpx.ConnectTimeout("CONNECT timed out"),  # 20 s CONNECT on ariel.muni.il, 30.11.2026
        httpx.ProxyError("502 Bad Gateway"),
        httpx.ProxyError("500 Internal Server Error"),  # holon.muni.il through it, 30.11.2026 ~00:20
        httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed"),  # past the tunnel: the site's
        httpx.ReadTimeout("read timed out"),  # shomron.org.il, rng.org.il
        httpx.RemoteProtocolError("Server disconnected"),  # oryehuda.muni.il
    ],
)
def test_a_site_that_does_not_answer_through_the_proxy_falls_back_at_once(failure: httpx.TransportError) -> None:
    http = http_with(municipal_proxy=MUNI, israel_vpn="http://vpn:8888", max_retries=3)
    scraper = _Probe(SourceSettings(cron=CRON, vpn=True, municipal_proxy=True), http, "UTC")

    def answer(proxy: str | None, request: httpx.Request) -> httpx.Response:
        if proxy == MUNI:
            raise type(failure)(str(failure), request=request)
        return httpx.Response(200)

    asked = routed(scraper, answer)
    assert get(scraper, 2) == [200, 200]
    assert asked == [MUNI, f"http://probe@{VPN_HOST}", f"http://probe@{VPN_HOST}"]  # one try on it, no retries
    assert base._municipal_dead == {}  # the proxy is up: that site only
    assert _Probe(SourceSettings(cron=CRON, vpn=True, municipal_proxy=True), http, "UTC").http.proxy == MUNI


CUT = "Failed to perform, curl: (56) Connection closed abruptly."  # beitberl.ac.il through it, 3.12.2026


def test_a_connection_the_proxy_cut_goes_through_it_again_a_few_times_a_run() -> None:
    http = http_with(municipal_proxy=MUNI, israel_vpn="http://vpn:8888", max_retries=3)
    scraper = _Probe(SourceSettings(cron=CRON, vpn=True, municipal_proxy=True), http, "UTC")
    cuts = iter([True, False, True, True])  # cut, answered, cut, cut again: the third cut leaves it

    def answer(proxy: str | None, request: httpx.Request) -> httpx.Response:
        if proxy == MUNI and next(cuts):
            raise httpx.ConnectError(CUT, request=request)
        return httpx.Response(200)

    asked = routed(scraper, answer)
    assert get(scraper, 2) == [200, 200]
    vpn = f"http://probe@{VPN_HOST}"
    assert asked == [MUNI, MUNI, MUNI, MUNI, vpn]
    assert base._municipal_dead == {}  # the proxy is up: not left by the other sources


def test_reads_on_the_municipal_proxy_give_up_sooner() -> None:
    http = HttpSettings(municipal_proxy=MUNI, timeout_seconds=120, municipal_proxy_timeout_seconds=20)
    scraper = _Probe(SourceSettings(cron=CRON, municipal_proxy=True), http, "UTC")
    assert scraper._new_client(MUNI).timeout.read == 20
    assert scraper._new_client("http://pool:1").timeout.read == 120
    assert scraper._new_client(MUNI).timeout.connect == 10


def test_on_the_municipal_proxy_every_request_gets_a_new_connection() -> None:
    """The paid proxy cut a connection used twice (Beit Berl, 5.12.2026: page 1 answered, pages 2-5 "curl: (56)
    Connection closed abruptly"; a new connection per page answered all five)."""
    http = HttpSettings(municipal_proxy=MUNI, impersonate="chrome")
    scraper = _Probe(SourceSettings(cron=CRON, municipal_proxy=True), http, "UTC")

    def transport(proxy: str) -> Any:
        return scraper._new_client(proxy)._transport

    assert transport(MUNI).fresh and not transport("http://pool:1").fresh
    plain = _Probe(SourceSettings(cron=CRON, municipal_proxy=True), HttpSettings(municipal_proxy=MUNI), "UTC")

    def keepalive(proxy: str) -> int:
        pool: Any = getattr(plain._new_client(proxy)._transport, "_pool")  # noqa: B009 - httpcore's private pool
        return pool._max_keepalive_connections

    assert keepalive(MUNI) == 0 and keepalive("http://pool:1") > 0


# ------------------------------------------------------------------ the proxy itself down
@pytest.mark.parametrize(
    "failure",
    [
        httpx.ProxyError("407 Proxy Authentication Required"),
        httpx.ConnectError("[Errno 111] Connection refused"),
        httpx.ConnectError("[Errno -2] Name or service not known"),
    ],
)
def test_the_proxy_down_is_left_by_every_source_with_one_warning(
    failure: httpx.TransportError, caplog: pytest.LogCaptureFixture
) -> None:
    http = http_with(municipal_proxy=MUNI, israel_vpn="http://vpn:8888")
    settings = SourceSettings(cron=CRON, vpn=True, municipal_proxy=True)
    first, second = _Probe(settings, http, "UTC"), _Probe(settings, http, "UTC")  # both started on it

    def answer(proxy: str | None, request: httpx.Request) -> httpx.Response:
        if proxy == MUNI:
            raise type(failure)(str(failure), request=request)
        return httpx.Response(200)

    asked_first, asked_second = routed(first, answer), routed(second, answer)
    with caplog.at_level(logging.DEBUG, logger="partylinks.scrapers.probe"):
        assert get(first, 2) == [200, 200]
        assert get(second, 2) == [200, 200]
    assert asked_first[0] == MUNI and MUNI not in asked_first[1:]
    assert MUNI not in asked_second  # found dead by the other: straight to its own route, no try
    warnings = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warnings) == 1 and "municipal proxy muni.example:3128 is down" in warnings[0]
    later = _Probe(settings, http, "UTC")  # a run starting meanwhile: its own route, as without the setting
    assert later.http.proxy == f"http://probe@{VPN_HOST}" and later.via_municipal_proxy() is None


def test_the_proxy_is_tried_again_after_its_dead_time() -> None:
    http = http_with(municipal_proxy=MUNI, israel_vpn="http://vpn:8888", municipal_proxy_dead_seconds=1800)
    base._municipal_dead[MUNI] = base.time.monotonic() - 1801
    assert _Probe(SourceSettings(cron=CRON, vpn=True, municipal_proxy=True), http, "UTC").http.proxy == MUNI


# ------------------------------------------------------------------ the secret
def test_proxy_credentials_never_reach_a_log_line_or_an_error(caplog: pytest.LogCaptureFixture) -> None:
    assert redact(f"ProxyError: cannot reach {MUNI}/x") == "ProxyError: cannot reach http://***@muni.example:3128/x"
    assert (
        redact("https://www.holon.muni.il/Havingfun/Pages/allevents.aspx")
        == "https://www.holon.muni.il/Havingfun/Pages/allevents.aspx"
    )
    http = http_with(municipal_proxy=MUNI, israel_vpn="http://vpn:8888", max_retries=0)
    scraper = _Probe(SourceSettings(cron=CRON, vpn=True, municipal_proxy=True), http, "UTC")

    def answer(proxy: str | None, request: httpx.Request) -> httpx.Response:
        try:
            raise OSError(f"tunnel to {proxy} failed")
        except OSError as cause:  # the URL echoed in the message and in its cause, as an HTTP library may
            raise httpx.ProxyError(f"500 from {proxy}", request=request) from cause

    routed(scraper, answer)
    with caplog.at_level(logging.DEBUG), pytest.raises(httpx.ProxyError) as raised:
        get(scraper)
    scraper.record_failure("https://www.ariel.muni.il unreachable", raised.value)
    texts = [str(raised.value), str(raised.value.__cause__), *scraper.failures, caplog.text]
    assert all("munipass" not in t and "muniuser" not in t for t in texts)
    assert "muni.example:3128" in caplog.text  # the host is still said


# ------------------------------------------------------------------ munievents: per site
def test_munievents_sends_only_the_sites_that_opt_in_through_the_municipal_proxy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[tuple[str | None, str]] = []
    dead = "www.ariel.muni.il"

    def client(self: BaseScraper[Any], proxy: str | None) -> httpx.AsyncClient:
        def handler(request: httpx.Request) -> httpx.Response:
            asked.append((proxy, request.url.host))
            if request.url.host == dead and proxy == MUNI:
                raise httpx.ConnectTimeout("CONNECT timed out", request=request)
            if request.url.path == "/events/json/":
                return httpx.Response(200, json=[])
            return httpx.Response(200, text="<html></html>", headers={"content-type": "text/html"})

        return httpx.AsyncClient(transport=httpx.MockTransport(handler))

    monkeypatch.setattr(MuniEventsScraper, "_new_client", client)
    settings = MuniEventsSettings(
        cron=CRON,
        vpn=True,
        sites=[
            MuniSite(url=f"https://{dead}", city="אריאל", municipal_proxy=True),
            MuniSite(url="https://www.nahariya.muni.il", city="נהריה", municipal_proxy=True),
            MuniSite(url="https://www.rehovot.muni.il", city="רחובות"),
        ],
    )
    vpn = f"http://munievents@{VPN_HOST}"

    def run(http: HttpSettings) -> list[Any]:
        scraper = MuniEventsScraper(settings, http, "Asia/Jerusalem")

        async def go() -> list[Any]:
            async with scraper:
                return [e async for e in scraper.scrape()]

        return asyncio.run(go())

    run(http_with(municipal_proxy=MUNI, israel_vpn="http://vpn:8888"))
    by_host: dict[str, list[str | None]] = {}
    for proxy, host in asked:
        by_host.setdefault(host, []).append(proxy)
    assert by_host["www.rehovot.muni.il"] == [vpn, vpn]  # not opted in: the VPN only, never the paid IP
    assert by_host["www.nahariya.muni.il"] == [MUNI, MUNI]
    assert by_host[dead] == [MUNI, vpn, vpn]  # its own route on the proxy's failure; the next site still on it
    asked.clear()
    run(http_with(israel_vpn="http://vpn:8888"))  # setting empty: every site on the VPN, as today
    assert {proxy for proxy, _ in asked} == {vpn}
