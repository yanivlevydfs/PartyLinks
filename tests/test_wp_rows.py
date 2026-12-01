"""BaseScraper.wp_rows: every page of a WordPress REST listing, also when the count is a multiple of a page."""

from __future__ import annotations

import asyncio

import httpx

from partylinks.config import get_settings
from partylinks.scrapers import build_scraper


def _rows(total: int, per_page: int, header: bool) -> tuple[list[int], list[int]]:
    scraper = build_scraper("namaltlv", get_settings())
    scraper.http.request_delay_seconds = 0
    pages = max(1, -(-total // per_page))
    asked: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        page = int(request.url.params["page"])
        asked.append(page)
        if page > pages:  # WordPress: a page past the last is a 400, not an empty list
            return httpx.Response(400, json={"code": "rest_post_invalid_page_number"})
        start = (page - 1) * per_page
        rows = list(range(start, min(start + per_page, total)))
        return httpx.Response(200, json=rows, headers={"X-WP-TotalPages": str(pages)} if header else {})

    async def go() -> list[int]:
        async with scraper:
            scraper._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
            return await scraper.wp_rows("https://namal.example/wp-json/wp/v2/event", per_page)

    return asyncio.run(go()), asked


def test_a_count_that_fills_its_last_page_stops_at_the_last_page() -> None:
    """200 events at 100 a page: the loop asked for page 3, WordPress answered 400 and the run failed (1.12.2026)."""
    rows, asked = _rows(200, 100, header=True)
    assert rows == list(range(200)) and asked == [1, 2]


def test_without_the_header_a_400_past_the_first_page_ends_the_listing() -> None:
    rows, asked = _rows(200, 100, header=False)
    assert rows == list(range(200)) and asked == [1, 2, 3]


def test_a_short_page_ends_it() -> None:
    rows, asked = _rows(150, 100, header=False)
    assert rows == list(range(150)) and asked == [1, 2]
