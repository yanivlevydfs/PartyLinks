"""A run keeps a kids' event whose 12-hour-clock start (01:30 for 13:30) looks over before enrichment fixes it."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select

from partylinks import retention
from partylinks import service as service_module
from partylinks.config import HttpSettings
from partylinks.db import EventRow
from partylinks.models import ScrapedEvent
from partylinks.scrapers.base import BaseScraper, SourceSettings
from tests.test_safety_nets import make_service

IL = ZoneInfo("Asia/Jerusalem")
DAY = (datetime.now(IL) + timedelta(days=2)).date()  # ahead of the real clock: only the run's check is moved


class _Kids(BaseScraper[SourceSettings]):
    name = "goout"
    settings_model = SourceSettings

    def __init__(self) -> None:
        super().__init__(SourceSettings(cron="0 * * * *"), HttpSettings(), "Asia/Jerusalem")

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        yield ScrapedEvent(
            source="goout", source_event_id="kids", url="https://e.example/kids", title="סדנת דורודנגו לילדים",
            start_at=datetime(DAY.year, DAY.month, DAY.day, 1, 30, tzinfo=IL), source_genres=["kids"],
        )  # fmt: skip


def test_a_kids_event_typed_at_half_past_one_is_kept_on_its_day(tmp_path: Path, monkeypatch: Any) -> None:
    """At 06:00 the raw 01:30 (+3 h) is over and the run skipped it before enrichment moved it to 13:30: the
    event vanished on its own day (1.12.2026)."""
    morning = datetime(DAY.year, DAY.month, DAY.day, 6, 0, tzinfo=IL)
    fixed = type("D", (datetime,), {"now": staticmethod(lambda tz=None: morning.astimezone(tz or UTC))})
    monkeypatch.setattr(retention, "datetime", fixed)
    service, db = make_service(tmp_path)
    monkeypatch.setattr(service_module, "build_scraper", lambda name, settings: _Kids())

    result = service.start_source("goout", trigger="test").result(timeout=60)
    service.shutdown()

    assert result.status == "success", result.error
    with db.session() as session:
        starts = session.scalars(select(EventRow.start_at).where(EventRow.source_event_id == "kids")).all()
    assert [s.astimezone(IL).hour for s in starts if s] == [13]  # kept, at its corrected hour
