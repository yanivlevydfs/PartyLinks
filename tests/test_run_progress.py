"""Each saved batch records the run's running totals on its row, so an interrupted run (a deploy's SIGKILL
cut a 4.7 h run, 7.12.2026) shows what it saved, not 0 found / 0 saved as if it had wasted the hours."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from sqlalchemy import select

from partylinks import service as service_module
from partylinks.config import HttpSettings
from partylinks.db import ScrapeRunRow
from partylinks.models import ScrapedEvent
from partylinks.scrapers.base import BaseScraper, SourceSettings
from tests.test_safety_nets import event, make_service


class _ThreeEvents(BaseScraper[SourceSettings]):
    name = "goout"
    settings_model = SourceSettings

    def __init__(self) -> None:
        super().__init__(SourceSettings(cron="0 * * * *"), HttpSettings(), "UTC")

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        for i in range(3):
            yield event(f"e{i}")


def test_each_batch_records_its_running_totals_on_the_run_row(tmp_path: Path, monkeypatch: Any) -> None:
    service, db = make_service(tmp_path)
    monkeypatch.setattr(service_module, "SAVE_BATCH_SIZE", 2)  # flush after two, so a batch lands mid-run
    monkeypatch.setattr(service_module, "build_scraper", lambda name, settings: _ThreeEvents())
    seen: list[tuple[int, int]] = []
    real = service._record_progress

    def spy(run_id: int, found: int, saved: int) -> None:
        seen.append((found, saved))
        real(run_id, found, saved)

    monkeypatch.setattr(service, "_record_progress", spy)
    try:
        result = service.start_source("goout", trigger="test").result(timeout=60)
        assert (result.events_found, result.events_saved) == (3, 3)
        assert (2, 2) in seen  # the first batch's totals were written to the row before the run ended
        with db.session(write=False) as session:
            row = session.execute(
                select(ScrapeRunRow.events_found, ScrapeRunRow.events_saved).where(ScrapeRunRow.id == result.run_id)
            ).one()
        assert tuple(row) == (3, 3)
    finally:
        service.shutdown()
