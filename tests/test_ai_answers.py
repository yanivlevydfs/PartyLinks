"""What AI answer engines read on the server's pages: dated events before places open every day, counts and prices of every
event, /about and /faq in full, and a link to every event and page (the AI search audit, 16.12.2026)."""

from __future__ import annotations

import re
from datetime import datetime, time, timedelta
from decimal import Decimal
from html import unescape
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from partylinks.api import create_app
from partylinks.db import EventRow
from partylinks.placecards import PLACE_LISTING
from partylinks.seo import _info_texts
from tests.test_storage_api import event, seed, settings_for

TZ = ZoneInfo("Asia/Jerusalem")


def _main(html: str) -> str:
    return unescape(html[html.index("<h1>") :])


def test_a_citys_page_lists_its_events_before_its_cafes_and_counts_all_of_them(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    settings.seo.list_limit = settings.seo.landing_rows = 5  # fewer than the city's events
    today = datetime.now(TZ).date()
    night = datetime.combine(today + timedelta(days=2), time(21), TZ)
    cafes = [
        event(f"c{i}", datetime.combine(today + timedelta(days=1), time(0), TZ), title=f"Cafe {i}") for i in range(4)
    ]
    db = seed(
        settings, [*cafes, *(event(f"p{i}", night + timedelta(days=i), title=f"Techno night {i}") for i in range(8))]
    )
    with db.session() as session:
        for row in session.query(EventRow):
            if row.title.startswith("Cafe"):
                row.extra = {**(row.extra or {}), PLACE_LISTING: True}
            else:  # the cheapest is far past the rows the page lists
                row.min_price, row.currency, row.entry_type = (
                    Decimal(30 if row.title.endswith("7") else 270),
                    "ILS",
                    "paid",
                )
        session.commit()
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        page = client.get("/city/tel-aviv?lang=en").text
        body = _main(page)
        assert "Cafe" not in body and body.index("Techno night 0") < body.index("Techno night 4")
        assert "there are 8 events in Tel Aviv. Coming up: Techno night 0, Techno night 1, Techno night 2." in body
        assert (
            "There are currently 8 events" in body
            and "from ₪30" in body
            and "270" not in body[body.index("cheapest") :]
        )
        assert 'type="text/markdown" href="/llms/city/tel-aviv.md"' in page  # every event of the city, with its link
        feed = client.get("/llms/city/tel-aviv.md").text
        assert len(re.findall(r"\]\(\S+/e/\w+\)", feed)) == 8


def test_places_fill_the_page_after_the_events(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    today = datetime.now(TZ).date()
    night = datetime.combine(today + timedelta(days=2), time(21), TZ)
    db = seed(settings, [event("c", datetime.combine(today + timedelta(days=1), time(0), TZ), title="Cafe"),
                         *(event(f"p{i}", night + timedelta(days=i), title=f"Techno night {i}") for i in range(3))])  # fmt: skip
    with db.session() as session:
        row = next(r for r in session.query(EventRow) if r.title == "Cafe")
        row.extra = {**(row.extra or {}), PLACE_LISTING: True}
        session.commit()
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        body = _main(client.get("/city/tel-aviv").text)
        assert body.index("Techno night 2") < body.index(">Cafe<")
        assert "כרגע יש 3 אירועים" in body


def test_about_and_faq_say_everything_without_javascript(tmp_path: Path) -> None:
    with TestClient(create_app(settings_for(tmp_path), start_scheduler=False)) as client:
        for lang, query in (("he", ""), ("en", "?lang=en")):
            faq = client.get(f"/faq{query}").text
            for question, answer in _info_texts()["faq"][lang]:
                assert question in _main(faq) and answer in _main(faq)
            assert '"FAQPage"' in faq
            about = _info_texts()["about"][lang]
            assert all(
                x in _main(client.get(f"/about{query}").text) for x in (about["why"], about["free"], *about["how"])
            )


def test_llms_txt_is_short_and_links_every_page_and_every_event(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from partylinks import llms_feed

    monkeypatch.setattr(llms_feed, "PAGE_SIZE", 2)
    settings = settings_for(tmp_path)
    night = datetime.combine(datetime.now(TZ).date() + timedelta(days=3), time(21), TZ)
    seed(settings, [event(f"t{i}", night + timedelta(minutes=i), title=f"Techno night {i}") for i in range(5)])
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        short = client.get("/llms.txt").text
        assert "/city/tel-aviv?lang=en" in short and "/city/tel-aviv/techno" not in short and "/llms/pages.md" in short
        pages = client.get("/llms/pages.md").text
        assert "/city/tel-aviv/techno)" in pages and "/city/tel-aviv/techno?lang=en)" in pages
        assert client.get("/llms/pages.md?page=2").status_code == 404
        # From the index alone, every event: each page of a busy day is linked.
        index, found = client.get("/llms-full.txt").text, set()
        for path in set(re.findall(r"\((?:https?://[^/)]+)(/llms/events/[^)]+)\)", index)):
            found |= set(re.findall(r"/e/\w+", client.get(path).text))
        assert len(found) == 5
