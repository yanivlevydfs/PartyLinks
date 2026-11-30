"""BiggerPicture shop (HOT Cinema, Movieland): a screening's regular ticket price, on trimmed real payloads."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

from partylinks.scrapers.biggerpicture import parse_event_tiers

FIXTURES = Path(__file__).parent / "fixtures" / "biggerpicture"


def _tiers(name: str) -> list[tuple[str, Decimal | None, Decimal | None, Decimal | None]]:
    payload = json.loads((FIXTURES / name).read_text("utf-8"))
    return [(t.name, t.price, t.service_fee, t.total_price) for t in parse_event_tiers(payload)]


def test_regular_ticket_only_with_online_fee() -> None:
    # Movieland Carmiel: pp 54.5 online, 4.5 of it the fee; concessions (tti 90) need an ID: left out.
    assert _tiers("event_min_1290-116268.json") == [("רגיל", Decimal("50.0"), Decimal("4.5"), Decimal("54.5"))]


def test_vip_hall_price() -> None:
    # HOT Cinema Kfar Saba VIP hall: 88.9 online (p stays 49, the plain hall's box-office price).
    assert _tiers("event_min_vip_1197-159071.json") == [("רגיל", Decimal("84.0"), Decimal("4.9"), Decimal("88.9"))]


def test_no_event() -> None:
    assert parse_event_tiers({"returnCode": 0, "recordCount": 0}) == []


def test_a_screening_not_on_sale_online_has_no_prices_not_a_failure() -> None:
    """400 "TicketGroupNotActiveInVenueSec": two films at HOT Grand Haifa made every run partial (Nov 2026)."""
    import asyncio
    import logging

    import httpx
    import pytest

    from partylinks.scrapers.biggerpicture import BiggerPicture

    def answer(status: int, body: dict) -> httpx.Response:
        return httpx.Response(status, json=body, request=httpx.Request("GET", "https://x/"))

    class Scraper:
        log = logging.getLogger("test")

        def __init__(self, status: int, name: str) -> None:
            self.status, self.name = status, name

        async def post_json(self, url: str, **_: object) -> dict:
            return {"token": "t"}

        async def get_json(self, url: str, **_: object) -> dict:
            response = answer(self.status, {"name": self.name})
            raise httpx.HTTPStatusError("bad", request=response.request, response=response)

    def tiers(status: int, name: str) -> list:
        shop = BiggerPicture(Scraper(status, name), "https://api", "WEB", "he")  # type: ignore[arg-type]
        return asyncio.run(shop.tiers(1195, "190131"))

    assert tiers(400, "TicketGroupNotActiveInVenueSec") == []
    assert tiers(400, "QueueAdmissionRequired") == []  # the shop's virtual queue for a busy sale (toMix, 30.11.2026)
    with pytest.raises(httpx.HTTPStatusError):  # any other error still counts
        tiers(400, "SomethingElse")
    with pytest.raises(httpx.HTTPStatusError):
        tiers(500, "TicketGroupNotActiveInVenueSec")
