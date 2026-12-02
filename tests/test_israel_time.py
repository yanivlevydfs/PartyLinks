"""Events abroad show Israel time, marked as such (the owner's call, 2.12.2026): the bot, the emails and the SEO text."""

from __future__ import annotations

from datetime import UTC, date, datetime

from partylinks import seo
from partylinks.bot.core import card
from partylinks.config import Settings
from partylinks.db import EventRow
from partylinks.mail import render

CFG = Settings()
# 21:00 in New York on Friday 4.12.2026 = 04:00 on Saturday 5.12 in Israel.
NY_EVENING = datetime(2026, 12, 5, 2, 0, tzinfo=UTC)


def _row(zone: str | None, start: datetime = NY_EVENING, time_known: bool = True) -> EventRow:
    return EventRow(start_at=start, time_known=time_known, time_zone=zone, local_date=date(2026, 12, 4))


def test_the_bot_shows_an_event_abroad_in_israel_time_marked() -> None:
    now = datetime(2026, 12, 1, 10, tzinfo=UTC)
    assert card.when(_row("America/New_York"), CFG, "he", now) == "🗓 שבת 5.12 · 04:00 (שעון ישראל)"
    assert card.when(_row("America/New_York"), CFG, "en", now).endswith("04:00 (Israel time)")
    assert card.when(_row(None), CFG, "he", now) == "🗓 שישי 4.12 · 04:00"  # in Israel: its listing's night, no mark
    assert "שעון ישראל" not in card.when(_row("America/New_York", time_known=False), CFG, "he", now)  # a date alone


def test_the_email_shows_an_event_abroad_in_israel_time_marked() -> None:
    abroad = {"start_at": NY_EVENING.isoformat(), "time_zone": "America/New_York"}
    assert render._when(abroad, "he", CFG.timezone).endswith("5.12 · 04:00 (שעון ישראל)")
    assert render._when({**abroad, "time_zone": None}, "he", CFG.timezone).endswith("5.12 · 04:00")


def test_the_seo_text_shows_an_event_abroad_in_israel_time_marked() -> None:
    assert seo._when(_row("America/New_York"), CFG, "he").endswith("05/12/2026 04:00 (שעון ישראל)")
    assert seo._when(_row("Asia/Jerusalem"), CFG, "en").endswith("05/12/2026 04:00")
