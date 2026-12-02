"""The holidays added 2.12.2026 (Simchat Torah, Family Day, Women's Day, Easter and Orthodox Easter, the Mawlid, Nabi
Shu'ayb, Shushan Purim's name): their dates, names, search words and genres, and the Sigd's Shabbat rule."""

from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from partylinks.config import get_settings
from partylinks.enrichment import Enricher
from partylinks.holiday_pages.core import upcoming
from partylinks.models import ScrapedEvent
from partylinks.search import _holiday, _next_holiday, date_ranges, easter, holiday_words

TZ = ZoneInfo("Asia/Jerusalem")
# Google's "Holidays in Israel" calendar (Catholic/Protestant and Armenian/Orthodox Easter Sunday), 2.12.2026.
EASTERS = {
    2021: ("2021-04-04", "2021-05-02"), 2022: ("2022-04-17", "2022-04-24"), 2023: ("2023-04-09", "2023-04-16"),
    2024: ("2024-03-31", "2024-05-05"), 2025: ("2025-04-20", "2025-04-20"), 2026: ("2026-04-05", "2026-04-12"),
    2027: ("2027-03-28", "2027-05-02"), 2028: ("2028-04-16", "2028-04-16"), 2029: ("2029-04-01", "2029-04-08"),
    2030: ("2030-04-21", "2030-04-28"), 2031: ("2031-04-13", "2031-04-13"),
}  # fmt: skip


@pytest.mark.parametrize("year", sorted(EASTERS))
def test_both_easters_match_googles_calendar(year: int) -> None:
    assert (easter(year).isoformat(), easter(year, orthodox=True).isoformat()) == EASTERS[year]


def test_the_new_holidays_dates() -> None:
    today = date(2026, 12, 2)
    expected = {
        # Hebcal's Israel calendar: Shmini Atzeret 23.10.2027, Family Day 7.2.2027 (30 Shevat).
        "simchat_torah": (date(2027, 10, 22), date(2027, 10, 23)),  # Hoshana Rabba to Simchat Torah
        "family_day": (date(2027, 2, 7), date(2027, 2, 7)),
        "womens_day": (date(2027, 3, 7), date(2027, 3, 8)),
        "easter": (date(2027, 3, 21), date(2027, 3, 29)),  # Palm Sunday to Easter Monday
        "orthodox_easter": (date(2027, 4, 25), date(2027, 5, 3)),
        "nabi_shuayb": (date(2027, 4, 24), date(2027, 4, 28)),  # by law 25 April, eve to the last day
        "mawlid": (date(2027, 8, 14), date(2027, 8, 15)),  # Google's, tentative
    }
    assert {key: _next_holiday(today, key) for key in expected} == expected
    assert _holiday(2026, "simchat_torah") == (date(2026, 10, 2), date(2026, 10, 3))
    assert _holiday(2026, "family_day") == (date(2026, 2, 17), date(2026, 2, 17))


def test_the_sigd_on_a_shabbat_is_the_thursday_before() -> None:
    assert _holiday(2028, "sigd") == (date(2028, 11, 16), date(2028, 11, 16))  # 29 Cheshvan 5789 a Saturday (Hebcal)
    assert _holiday(2027, "sigd") == (date(2027, 11, 29), date(2027, 11, 29))  # a Monday: its own day


def test_every_holiday_is_dated_for_three_years() -> None:
    names = get_settings().holiday_pages.names
    for year in (2026, 2027, 2028):
        for key in names:
            start, end = _holiday(year, key)
            assert start <= end and (end - start).days < 40, (key, year)


def test_titles_search_words_and_seasons() -> None:
    cfg = get_settings()
    titles = {h.key: (h.he, h.en) for h in upcoming(cfg, date(2026, 12, 2))}
    assert titles["womens_day"] == ("יום האישה", "Women's Day")  # not "Women'S Day"
    assert titles["nabi_shuayb"] == ("חג הנביא שועייב", "Nabi Shu'ayb")
    assert titles["easter"] == ("חג הפסחא", "Easter") and titles["mawlid"][0] == "חג מולד הנביא"
    words = date_ranges(date(2026, 12, 2), holiday_words(cfg), frozenset(cfg.holiday_pages.seasons))
    assert words["שמחת תורה"] == (date(2027, 10, 22), date(2027, 10, 23)) and "בשמחת תורה" in words
    assert words["יום האישה"] == (date(2027, 3, 7), date(2027, 3, 8))
    assert words["שושן פורים"] == words["פורים"]
    # A community's day finds its own events (a genre), not every event on its dates.
    assert not {"פסחא", "מולד הנביא", "נבי שועייב", "יום המשפחה"} & set(words)
    assert {h.key: h.genre for h in upcoming(cfg, date(2026, 12, 2)) if h.key in ("easter", "family_day")} == {
        "easter": "easter",
        "family_day": "kids",
    }


def test_the_new_holiday_genres_and_their_traps() -> None:
    s = get_settings()
    enricher = Enricher(s.enrichment, s.timezone)
    keys = {"easter", "mawlid", "nabi_shuayb"}

    def genres(title: str, when: datetime) -> set[str]:
        e = ScrapedEvent(source="t", source_event_id=title, url="https://x.example/e", title=title, start_at=when)
        enriched = enricher.enrich(e)
        return set(enriched.genres if enriched else []) & keys

    spring = datetime(2027, 4, 1, 20, tzinfo=TZ)
    assert genres("Easter Sunday brunch in Jaffa", spring) == {"easter"}
    assert genres("תהלוכת חג הפסחא בנצרת", spring) == {"easter"}
    assert genres("احتفال عيد الفصح المجيد", spring) == {"easter"}
    assert genres("זיארת נבי שועייב", datetime(2027, 4, 25, 10, tzinfo=TZ)) == {"nabi_shuayb"}
    assert genres("مسيرة المولد النبوي في عكا", datetime(2027, 8, 14, 18, tzinfo=TZ)) == {"mawlid"}
    # Not Easter: "Eastern", Passover ("פסח"); and an Easter-named party far from Easter is off season.
    assert genres("Eastern European folk night", spring) == set()
    assert genres("מסיבת פסח בגגרין", spring) == set()
    assert genres("Easter Sunday brunch in Jaffa", datetime(2027, 11, 1, 20, tzinfo=TZ)) == set()


def test_every_holiday_has_its_picture_and_no_day_of_mourning_has_one() -> None:
    from pathlib import Path

    from PIL import Image

    cfg = get_settings()
    pictures = Path(__file__).resolve().parents[1] / "web/public/holidays"
    assert set(cfg.holiday_pages.art) == set(cfg.holiday_pages.names)  # scripts/holiday_art.py
    for art in set(cfg.holiday_pages.art.values()):
        assert Image.open(pictures / f"{art}.webp").size == (2400, 240), art
        assert Image.open(pictures / f"{art}-og.webp").size == (1200, 630), art
        assert (pictures / f"{art}-og.webp").stat().st_size < 60_000, art
    for key in cfg.mourning.days:
        assert key not in cfg.holiday_pages.art and not list(pictures.glob(f"{key}*")), key
