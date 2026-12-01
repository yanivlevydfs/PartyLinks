"""Holidays for search and answer engines: the holiday pages and the holiday genres' pages link each other, answer
"when is it?", list their events with the events' own data; llms.txt names the holiday pages, and /llms-full.txt
indexes every upcoming event a day at a time."""

from __future__ import annotations

import json
import re
from datetime import datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from partylinks.api import create_app
from partylinks.holiday_pages.core import upcoming
from tests.test_storage_api import event, seed, settings_for

TZ = ZoneInfo("Asia/Jerusalem")
LD = re.compile(r'<script type="application/ld\+json">(.*?)</script>', re.DOTALL)


def _jsonld(html: str, kind: str) -> dict[str, Any]:
    return next(d for d in (json.loads(x) for x in LD.findall(html)) if d.get("@type") == kind)


def test_holiday_pages_for_search_and_ai(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    xmas = next(h for h in upcoming(settings, datetime.now(TZ).date()) if h.key == "christmas")
    night = datetime.combine(xmas.start, time(20), TZ)  # today at the latest: the day after fell off its last day
    seed(settings, [event(str(i), night + timedelta(hours=i), title=f"Christmas Market Ramada – Friday Entry {i}")
                    for i in range(3)])  # fmt: skip
    year = xmas.start.year
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        page = client.get("/holiday/christmas").text
        assert f"מתי חג המולד {year}?" in page and xmas.start.strftime("%d.%m.%Y") in page  # the season's dates
        assert 'href="/genre/christmas"' in page and 'href="/genre/christmas_markets"' in page
        assert 'href="/holidays"' in page
        items = _jsonld(page, "ItemList")["itemListElement"]
        first = items[0]["item"]  # the event itself, not its link alone
        assert "/e/" in first["url"]
        assert first["startDate"] and first["location"]["address"]["addressCountry"] == "IL"
        # No "image": JSON-LD names only our stored copies (331a211), and the test downloads none.
        assert first["eventStatus"].endswith("EventScheduled") and first["offers"] and "image" not in first
        assert "/go/" in first["offers"][0]["url"]

        genre = client.get("/genre/christmas").text
        assert 'href="/holiday/christmas"' in genre and f"מתי חג המולד {year}?" in genre
        assert "אירועי חג המולד" in genre and "אירועי החג המולד" not in genre  # no ה before a two-word name
        assert "item" in _jsonld(genre, "ItemList")["itemListElement"][0]
        info = client.get("/landing-info", params={"path": "/genre/christmas_markets", "lang": "en"}).json()
        assert info["links"][0]["path"] == "/holiday/christmas"

        hub = client.get("/holidays").text
        assert "מה החג הבא?" in hub and "החגים הקרובים בישראל" in hub
        assert any(i["url"].endswith("/holiday/christmas") for i in _jsonld(hub, "ItemList")["itemListElement"])

        llms = client.get("/llms.txt").text
        assert llms.index("## Holidays") < llms.index("## Pages") and "/holiday/christmas?lang=en" in llms
        assert "## Citing events" in llms and "/llms-full.txt" in llms
        assert "/llms-full.txt" in client.get("/robots.txt").text


def test_llms_full_indexes_every_event_a_day_a_file(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    day = datetime.now(TZ).date() + timedelta(days=3)
    seed(settings, [event(str(i), datetime.combine(day, time(21), TZ) + timedelta(minutes=i)) for i in range(3)])
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        full = client.get("/llms-full.txt")
        assert full.status_code == 200 and full.headers["content-type"].startswith("text/markdown")
        assert f"/llms/events/{day.isoformat()}.md): 3 events" in full.text
        listing = client.get(f"/llms/events/{day.isoformat()}.md")
        assert listing.status_code == 200 and listing.text.count("](http://localhost:8000/e/") == 3
        assert "tickets: http://localhost:8000/go/" in listing.text and "Israel" in listing.text
        assert client.get(f"/llms/events/{day.isoformat()}.md?page=2").status_code == 404
        assert client.get("/llms/events/not-a-day.md").status_code == 404
        assert client.get("/llms/events/2099-01-01.md").status_code == 404  # beyond the furthest day: never cached
