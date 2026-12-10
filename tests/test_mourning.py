"""Days of mourning (partylinks.mourning): their dates, their hours, and no party of those hours in promotion."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from partylinks.api import create_app
from partylinks.config import Settings
from partylinks.db import EventRow
from partylinks.home_rails.config import HomeRail
from partylinks.mourning import core
from tests.test_storage_api import event, seed, settings_for

IL = ZoneInfo("Asia/Jerusalem")
# Hebcal's Israel calendar (hebcal.com/hebcal?v=1&cfg=json&maj=on&min=on&mod=on&i=on&year=...), checked 28.11.2026
# (the Oct 7 and Rabin memorial days 2.12.2026).
HEBCAL = {
    2026: {"yom_hashoah": "2026-04-14", "memorial_day": "2026-04-21", "tisha_bav": "2026-07-23", "yom_kippur": "2026-09-21", "oct7_memorial": "2026-10-05", "rabin_memorial": "2026-10-22"},
    2027: {"yom_hashoah": "2027-05-04", "memorial_day": "2027-05-11", "tisha_bav": "2027-08-12", "yom_kippur": "2027-10-11", "oct7_memorial": "2027-10-25", "rabin_memorial": "2027-11-11"},
    2028: {"yom_hashoah": "2028-04-24", "memorial_day": "2028-05-01", "tisha_bav": "2028-08-01", "yom_kippur": "2028-09-30", "oct7_memorial": "2028-10-15", "rabin_memorial": "2028-11-01"},
    2029: {"yom_hashoah": "2029-04-12", "memorial_day": "2029-04-18", "tisha_bav": "2029-07-22", "yom_kippur": "2029-09-19", "oct7_memorial": "2029-10-03", "rabin_memorial": "2029-10-21"},
    2030: {"yom_hashoah": "2030-04-30", "memorial_day": "2030-05-07", "tisha_bav": "2030-08-08", "yom_kippur": "2030-10-07", "oct7_memorial": "2030-10-21", "rabin_memorial": "2030-11-07"},
}  # fmt: skip


# Hebcal's Yom Yerushalayim (28 Iyar, never moved), the Ethiopian Jews' memorial day by law (and Google's calendar).
YOM_YERUSHALAYIM = {2026: "2026-05-15", 2027: "2027-06-04", 2028: "2028-05-24", 2029: "2029-05-13", 2030: "2030-05-31"}


@pytest.mark.parametrize("year", sorted(HEBCAL))
def test_dates_match_hebcal(year: int) -> None:
    own = {"october_7", "ethiopian_jews_memorial"}  # a Gregorian date; on Jerusalem Day (below)
    hebrew = {key: rule for key, rule in core.RULES.items() if key not in own}
    assert {key: rule(year).isoformat() for key, rule in hebrew.items()} == HEBCAL[year]
    assert core.october_7(year) == date(year, 10, 7)
    assert core.ethiopian_jews_memorial(year).isoformat() == YOM_YERUSHALAYIM[year]


def test_moved_days() -> None:
    assert core.yom_hashoah(2028) == date(2028, 4, 24)  # 27 Nisan a Sunday: Monday 28
    assert core.yom_hashoah(2029) == date(2029, 4, 12)  # 27 Nisan a Friday: Thursday 26
    assert core.tisha_bav(2029) == date(2029, 7, 22)  # 9 Av a Shabbat: Sunday 10 Av
    assert core.oct7_memorial(2028) == date(2028, 10, 15)  # 24 Tishrei a Shabbat: Sunday 25
    assert core.rabin_memorial(2026) == date(2026, 10, 22)  # 12 Cheshvan a Friday: Thursday 11


def test_windows_from_the_eve_and_memorial_day_ends_at_independence_day() -> None:
    cfg = Settings()
    s = cfg.mourning
    by_key = {w.key: w for w in core.windows(cfg, 2027)}
    assert set(by_key) == set(s.days)
    assert by_key["yom_hashoah"].start == datetime(2027, 5, 3, s.eve_hour, tzinfo=IL)
    memorial = by_key["memorial_day"]
    assert memorial.start == datetime(2027, 5, 10, s.eve_hour, tzinfo=IL)
    assert memorial.end == datetime(2027, 5, 11, tzinfo=IL) + timedelta(hours=s.days["memorial_day"].end_hour)


def test_current_only_while_on_or_ahead_hours_before() -> None:
    cfg = Settings()
    cfg.mourning.ahead_hours = 0
    eve = datetime(2027, 10, 10, cfg.mourning.eve_hour, tzinfo=IL)  # Yom Kippur's eve
    assert core.current(cfg, eve - timedelta(hours=1)) == []
    assert [w.key for w in core.current(cfg, eve)] == ["yom_kippur"]
    assert core.tag(cfg, eve) and not core.tag(cfg, eve - timedelta(hours=1))  # the rows rebuild as it begins
    cfg.mourning.ahead_hours = 2
    assert [w.key for w in core.current(cfg, eve - timedelta(hours=1))] == ["yom_kippur"]
    cfg.mourning.enabled = False
    assert core.clauses(cfg, eve) == []


def _events(start: datetime) -> list:  # type: ignore[type-arg]
    after = start + timedelta(days=3)  # past the window
    return [
        event("party_in", start, title="Rave", source_genres=["techno"]),
        event("club_in", start + timedelta(hours=2), title="Club", source_genres=["nightclubs"]),
        event("lecture_in", start, title="Lecture on history", source_genres=["lectures"]),
        event("party_after", after, title="Rave later", source_genres=["techno"]),
    ]


def test_a_party_in_the_hours_is_left_out_a_lecture_and_a_later_party_stay(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    eve = datetime(2027, 5, 3, settings.mourning.eve_hour, tzinfo=IL)  # Yom HaShoah 2027's eve
    db = seed(settings, _events(eve + timedelta(hours=3)))
    where = core.clauses(settings, eve + timedelta(minutes=5))
    assert where
    with db.session() as session:
        kept = set(session.scalars(select(EventRow.source_event_id).where(*where)))
    assert kept == {"lecture_in", "party_after"}


def test_home_rows_leave_out_parties_in_the_hours(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = settings_for(tmp_path)
    settings.home_rails.rows = [HomeRail(key="parties", genre=["g_parties"]), HomeRail(key="everything")]
    now = datetime.now(UTC).replace(microsecond=0)
    window = core.Window("yom_hashoah", now - timedelta(hours=1), now + timedelta(days=1))
    monkeypatch.setattr(core, "windows", lambda cfg, year: [window])
    seed(settings, _events(now + timedelta(hours=3)))
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        rails = client.get("/events/rails").json()["rails"]
    assert [e["id"] for e in rails["parties"]] == ["test:party_after"]
    assert {e["id"] for e in rails["everything"]} == {"test:lecture_in", "test:party_after"}
    # Listings stay complete.
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        listed = {e["id"] for e in client.get("/events").json()["items"]}
    assert {"test:party_in", "test:club_in", "test:lecture_in", "test:party_after"} <= listed


# ---- A day of mourning or memorial is never a holiday (the owner's rule, 2.12.2026): every surface.


def test_holidays_whose_dates_hold_a_day_of_mourning() -> None:
    """Independence Day's eve is Memorial Day every year; Halloween 2027 holds the Oct 7 memorial day, Orthodox
    Easter 2027 Yom HaShoah's eve: core.between finds them, and core.outside keeps their hours off the holiday."""
    from partylinks.search import _holiday

    cfg = Settings()
    for year in range(2026, 2031):
        assert "memorial_day" in {w.key for w in core.between(cfg, *_holiday(year, "independence_day"))}
    assert [w.key for w in core.between(cfg, *_holiday(2027, "halloween"))] == ["oct7_memorial"]
    assert [w.key for w in core.between(cfg, *_holiday(2027, "orthodox_easter"))] == ["yom_hashoah"]
    # 7 October on Sukkot (2028: its eve on the holiday's 3rd day), Rabin's day in Halloween's week 2028.
    assert [w.key for w in core.between(cfg, *_holiday(2028, "sukkot"))] == ["october_7"]
    for year in range(2026, 2031):  # the Ethiopian Jews' memorial day is Jerusalem Day, every year
        assert [w.key for w in core.between(cfg, *_holiday(year, "jerusalem_day"))] == ["ethiopian_jews_memorial"]
    assert [w.key for w in core.between(cfg, *_holiday(2028, "halloween"))] == ["rabin_memorial"]
    assert core.between(cfg, *_holiday(2027, "hanukkah")) == []
    cfg.mourning.enabled, cfg.mourning.genres = False, []  # the party switch: holidays still leave the day out
    assert core.outside(cfg, *_holiday(2027, "independence_day"))


def _independence(settings: Settings) -> tuple:  # type: ignore[type-arg]
    from partylinks.holiday_pages.core import upcoming

    today = datetime.now(IL).date()
    h = next(h for h in upcoming(settings, today) if h.key == "independence_day")
    memorial = h.start  # the eve: Memorial Day, until 20:00
    if memorial <= today:
        pytest.skip("Memorial Day is today: its hours are partly past")
    at = lambda d, hour: datetime.combine(d, datetime.min.time(), IL) + timedelta(hours=hour)
    events = [
        event("ceremony", at(memorial, 11), title="טקס יום הזיכרון", source_genres=["lectures"]),
        event("early_party", at(memorial, 19), title="Rave early", source_genres=["techno"]),
        event("eve_party", at(memorial, 21), title="Independence eve rave", source_genres=["techno"]),
        event("day_show", at(h.end, 13), title="Independence day show", source_genres=["live_show"]),
    ]
    return h, events


def test_the_independence_day_page_row_and_count_leave_out_memorial_day(tmp_path: Path) -> None:
    from partylinks.holiday_pages.core import counts, where

    settings = settings_for(tmp_path)
    h, events = _independence(settings)
    db = seed(settings, events)
    with db.session() as session:
        listed = set(session.scalars(select(EventRow.source_event_id).where(*where(h, settings))))
        n = counts(session, [h], settings)[h.key]
    assert listed == {"eve_party", "day_show"} and n == 2  # where(): its page, home row and bot button


def test_a_holidays_search_words_leave_out_memorial_day(tmp_path: Path) -> None:
    from partylinks.search import smart_filters

    settings = settings_for(tmp_path)
    _, events = _independence(settings)
    db = seed(settings, events)
    with db.session() as session:
        found = set(session.scalars(select(EventRow.source_event_id).where(*smart_filters("יום העצמאות", settings))))
    assert found == {"eve_party", "day_show"}


def test_no_holiday_row_or_bot_button_in_a_days_hours(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from partylinks import search
    from partylinks.bot.core import highlights

    settings = settings_for(tmp_path)
    today = datetime.now(IL).date()
    end = today + timedelta(days=5)
    monkeypatch.setitem(search.YEARLY_DATES, "valentines", ((today.month, today.day), (end.month, end.day)))
    settings.home_rails.rows = [HomeRail(key="val_talks", holiday="valentines", genre=["lectures"])]
    tomorrow = datetime.combine(today + timedelta(days=1), datetime.min.time(), IL) + timedelta(hours=12)
    seed(
        settings,
        [
            event(f"t{i}", tomorrow + timedelta(hours=i), title=f"Talk {i}", source_genres=["lectures"])
            for i in range(3)
        ],
    )
    now = datetime.now(UTC)
    on = core.Window("memorial_day", now - timedelta(hours=1), now + timedelta(minutes=30))
    off = core.Window("memorial_day", now - timedelta(days=3), now - timedelta(days=2))
    for window, festive in ((off, True), (on, False)):
        monkeypatch.setattr(core, "windows", lambda cfg, year, w=window: [w])
        with TestClient(create_app(settings, start_scheduler=False)) as client:
            body = client.get("/events/rails").json()
        # any holiday banner: a real one may lead (10.12.2026 is Hanukkah, it beat the faked Valentine's)
        assert (body["holiday"] is not None) is festive
        assert bool(body["rails"].get("val_talks")) is festive
        assert ("valentines" in {h.key for h in highlights._coming(settings)}) is festive


def test_until_reaches_the_coming_days() -> None:
    cfg = Settings()
    cfg.mourning.ahead_hours = 0
    eve = datetime(2027, 5, 3, cfg.mourning.eve_hour, tzinfo=IL)  # Yom HaShoah's eve
    thursday = eve - timedelta(days=3)
    assert core.current(cfg, thursday) == [] and core.clauses(cfg, thursday) == []
    assert [w.key for w in core.current(cfg, thursday, until=eve + timedelta(hours=1))] == ["yom_hashoah"]


def test_the_bot_picks_and_the_mail_digest_leave_out_the_hours_ahead(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The weekend's digest (bot and email) goes out days before: our picks look up to their last day."""
    from partylinks.bot.core import picks as picks_module
    from partylinks.mail import jobs

    settings = settings_for(tmp_path)
    start = datetime.now(IL) + timedelta(minutes=30)
    db = seed(settings, [event("kept", start, title="Kept"), event("dropped", start, title="Dropped")])
    seen: list[datetime | None] = []

    def fake(cfg: Settings, now: datetime, until: datetime | None = None) -> list:  # type: ignore[type-arg]
        seen.append(until)
        return [EventRow.title != "Dropped"]

    monkeypatch.setattr(picks_module, "mourning", fake)
    with db.session() as session:
        rows = picks_module.picks(session, settings, None, "tonight", start.date(), 10)
    assert [r.title for r in rows] == ["Kept"] and seen[-1] is not None and seen[-1].date() > start.date()
    monkeypatch.setattr(jobs, "mourning", fake)
    from partylinks.accounts.models import UserRow

    with db.session() as session:
        jobs.digest_parts(settings, session, UserRow(id="u", email="u@example.com", locale="en"))
    assert seen[-1] is not None and seen[-1] >= datetime.now(IL) + timedelta(days=6)


def test_the_config_refuses_a_day_of_mourning_as_a_holiday() -> None:
    from pydantic import ValidationError

    from partylinks.config import get_settings

    cfg = get_settings()
    pages, names = cfg.holiday_pages.model_dump(), cfg.holiday_pages.names
    with pytest.raises(ValidationError, match="a day of mourning is no holiday: yom_kippur"):
        Settings(holiday_pages=pages | {"names": names | {"yom_kippur": ["יום כיפור"]}})
    with pytest.raises(ValidationError, match="a day of mourning is no holiday"):  # its name on a holiday
        Settings(holiday_pages=pages | {"names": names | {"sigd": ["סיגד", "יום הזיכרון ליצחק רבין"]}})
    enrichment = cfg.enrichment.model_dump()
    with pytest.raises(ValidationError, match="a day of mourning is no holiday: tisha_bav"):
        Settings(enrichment=enrichment | {"holiday_genres": [*cfg.enrichment.holiday_genres, "tisha_bav"]})


def test_jerusalem_day_waits_out_the_ethiopian_jews_memorial_day(tmp_path: Path) -> None:
    """Its hours (the eve from 18:00 to the day's end) cover Jerusalem Day's: its page, count, home row and bot button
    (where) and its search words list only what starts before them; its row and button hide then (core.quiet)."""
    from partylinks.holiday_pages.core import counts, upcoming, where
    from partylinks.search import smart_filters

    settings = settings_for(tmp_path)
    today = datetime.now(IL).date()
    h = next(h for h in upcoming(settings, today) if h.key == "jerusalem_day")
    if h.start <= today:
        pytest.skip("Jerusalem Day's eve is today")
    at = lambda d, hour: datetime.combine(d, datetime.min.time(), IL) + timedelta(hours=hour)
    db = seed(settings, [
        event("eve_noon", at(h.start, 12), title="Walking tour", source_genres=["tours"]),
        event("eve_night", at(h.start, 21), title="Jerusalem night party", source_genres=["techno"]),
        event("day_show", at(h.end, 13), title="Flag day show", source_genres=["live_show"]),
    ])  # fmt: skip
    with db.session() as session:
        listed = set(session.scalars(select(EventRow.source_event_id).where(*where(h, settings))))
        n = counts(session, [h], settings)[h.key]
        found = set(session.scalars(select(EventRow.source_event_id).where(*smart_filters("יום ירושלים", settings))))
    assert listed == found == {"eve_noon"} and n == 1
    eve = datetime.combine(h.start, datetime.min.time(), IL) + timedelta(hours=settings.mourning.eve_hour)
    assert core.quiet(settings, eve + timedelta(hours=1)) and core.quiet(settings, eve + timedelta(hours=20))
