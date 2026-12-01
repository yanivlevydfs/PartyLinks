"""A run that finds events but keeps none (every date past after a site change) unlists nothing and is a bad run."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import select

from partylinks import service as service_module
from partylinks.config import HttpSettings
from partylinks.db import EventRow
from partylinks.models import ScrapedEvent
from partylinks.scrapers.base import BaseScraper, SourceSettings
from tests.test_safety_nets import event, make_service


class _AllPast(BaseScraper[SourceSettings]):
    """The site's dates now parse a year back: every event "found", every one already over."""

    name = "goout"
    settings_model = SourceSettings

    def __init__(self) -> None:
        super().__init__(SourceSettings(cron="0 * * * *"), HttpSettings(), "UTC")

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        for i in range(3):
            past = event(f"p{i}")
            past.start_at = datetime.now(UTC) - timedelta(days=365)
            yield past


def test_a_run_that_keeps_nothing_unlists_nothing(tmp_path: Path, monkeypatch: Any) -> None:
    service, db = make_service(tmp_path)
    try:
        service._save([event("kept")], [])  # an upcoming event the source listed before
        monkeypatch.setattr(service_module, "build_scraper", lambda name, settings: _AllPast())
        result = service.start_source("goout", trigger="test").result(timeout=60)
        assert (result.events_found, result.events_saved) == (3, 0)
        with db.session(write=False) as session:
            listed = session.scalars(select(EventRow.is_listed).where(EventRow.source_event_id == "kept")).one()
        assert listed is not False  # still on the site: a run that kept nothing proves nothing is gone
        assert service.health.problem(result) == "3 found, none saved"
    finally:
        service.shutdown()
