"""The days of mourning and memorial's dates (Israel's law and custom) and the clauses that keep them from being
promoted as party days: ``clauses`` (no party of their hours in a promoted list) and ``outside`` (no event of
their hours on a holiday's page, row, bot button or search: Independence Day's eve is Memorial Day).

A day's hours: from its eve at ``eve_hour`` to the day at its ``end_hour`` (Israel time). ``clauses`` gives the
WHERE that a promoted list (home rows, the week's top, the bot's highlights, paid picks) adds while those hours
are on (or ``ahead_hours`` before): no event of ``genres`` starting in them. ``tag`` changes when they begin and
end, so the cached home rows (home_rails.RowCache) rebuild then.
"""

from __future__ import annotations

import json
import warnings
from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta
from functools import lru_cache
from typing import NamedTuple
from zoneinfo import ZoneInfo

from convertdate import hebrew
from sqlalchemy import ColumnElement, and_, not_, or_

from partylinks.config import Settings
from partylinks.db import EventRow
from partylinks.search import _holiday

_DAY = timedelta(days=1)


def _hebrew(year: int, month: int, day: int) -> date:
    """A Hebrew date in a Gregorian year: Tishrei to Kislev (Sep-Dec) are of Hebrew year ``year + 3761``; Tevet to
    Adar (Jan-Mar) and Nisan to Elul of ``year + 3760``."""
    with warnings.catch_warnings():  # convertdate 2.5.1 calls its own deprecated month_days()
        warnings.filterwarnings("ignore", "month_days is deprecated", DeprecationWarning)
        autumn = hebrew.TISHRI <= month <= hebrew.KISLEV
        return date(*hebrew.to_gregorian(year + (3761 if autumn else 3760), month, day))


def yom_hashoah(year: int) -> date:
    """27 Nisan; on a Friday the Thursday before (26), on a Sunday the Monday after (28)."""
    d = _hebrew(year, hebrew.NISAN, 27)
    return d + {4: -_DAY, 6: _DAY}.get(d.weekday(), 0 * _DAY)


def memorial_day(year: int) -> date:
    """The day before Independence Day (search's rule: 5 Iyar, moved off Friday / Saturday / Monday)."""
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", "month_days is deprecated", DeprecationWarning)
        return _holiday(year, "independence_day")[0]


def tisha_bav(year: int) -> date:
    """9 Av; on a Shabbat the Sunday after (10 Av)."""
    d = _hebrew(year, hebrew.AV, 9)
    return d + (_DAY if d.weekday() == 5 else 0 * _DAY)


def yom_kippur(year: int) -> date:
    """10 Tishrei."""
    return _hebrew(year, hebrew.TISHRI, 10)


def oct7_memorial(year: int) -> date:
    """The memorial day for the fallen of the Swords of Iron war (7 October): 24 Tishrei; on a Shabbat the Sunday
    after (25). Hebcal's "Swords of Iron War Memorial Day"."""
    d = _hebrew(year, hebrew.TISHRI, 24)
    return d + (_DAY if d.weekday() == 5 else 0 * _DAY)


def rabin_memorial(year: int) -> date:
    """Yitzhak Rabin's memorial day: 12 Cheshvan; on a Friday the Thursday before (11)."""
    d = _hebrew(year, hebrew.HESHVAN, 12)
    return d - (_DAY if d.weekday() == 4 else 0 * _DAY)


def october_7(year: int) -> date:
    """7 October itself (the Gregorian date of the 2023 massacre), beside the state's day on 24 Tishrei (the owner's
    call, 2.12.2026); it can fall on Sukkot or Simchat Torah (as in 2023): the day of mourning wins."""
    return date(year, 10, 7)


def ethiopian_jews_memorial(year: int) -> date:
    """The memorial day for the Ethiopian Jews who perished on their way to Israel: by law on Jerusalem Day, 28 Iyar,
    unmoved (Google's "Holidays in Israel" calendar 2021-2031; Hebcal's Yom Yerushalayim). Its hours cover Jerusalem
    Day's: the day of mourning wins (the owner's call, 2.12.2026)."""
    return _hebrew(year, hebrew.IYYAR, 28)


RULES: dict[str, Callable[[int], date]] = {
    "yom_hashoah": yom_hashoah,
    "memorial_day": memorial_day,
    "tisha_bav": tisha_bav,
    "yom_kippur": yom_kippur,
    "oct7_memorial": oct7_memorial,
    "rabin_memorial": rabin_memorial,
    "october_7": october_7,
    "ethiopian_jews_memorial": ethiopian_jews_memorial,
}


@lru_cache(maxsize=64)
def _day(key: str, year: int) -> date:
    """A rule's day in a year, worked out once (every events request asks whether a day's hours are on)."""
    return RULES[key](year)


class Window(NamedTuple):
    key: str
    start: datetime  # aware, the eve at eve_hour
    end: datetime  # aware, exclusive


def windows(cfg: Settings, year: int) -> list[Window]:
    """Each configured day's hours in a Gregorian year, by start."""
    s, tz = cfg.mourning, ZoneInfo(cfg.timezone)
    out = []
    for key, day in s.days.items():
        d = _day(key, year)
        start = datetime.combine(d - _DAY, time(s.eve_hour), tzinfo=tz)
        end = datetime.combine(d, time(), tzinfo=tz) + timedelta(hours=day.end_hour)
        out.append(Window(key, start, end))
    return sorted(out, key=lambda w: w.start)


def current(cfg: Settings, now: datetime, until: datetime | None = None) -> list[Window]:
    """The days whose hours are on at ``now`` (aware), or begin within ``ahead_hours`` (or by ``until``: a list of
    the coming days, the weekend's digest)."""
    s = cfg.mourning
    if not s.enabled or not s.days or not s.genres:
        return []
    soon = max(now + timedelta(hours=s.ahead_hours), until or now)
    local = now.astimezone(ZoneInfo(cfg.timezone))
    years = range(local.year, soon.astimezone(ZoneInfo(cfg.timezone)).year + 2)
    return [w for y in years for w in windows(cfg, y) if w.start <= soon and w.end > now]


def quiet(cfg: Settings, now: datetime) -> bool:
    """A day of mourning's hours are on at ``now`` (aware), or begin within ``ahead_hours``: no holiday row, banner
    or bot button then (no festive "Independence Day" on Memorial Day), whatever ``enabled`` and ``genres`` say."""
    if not cfg.mourning.days:
        return False
    soon = now + timedelta(hours=cfg.mourning.ahead_hours)
    year = now.astimezone(ZoneInfo(cfg.timezone)).year
    return any(w.start <= soon and w.end > now for y in (year, year + 1) for w in windows(cfg, y))


def between(cfg: Settings, first: date, last: date) -> list[Window]:
    """The days whose hours fall on the local dates ``first`` to ``last`` (a holiday's), whatever ``enabled`` and
    ``genres`` say: a day of mourning is never part of a holiday."""
    if not cfg.mourning.days:
        return []
    tz = ZoneInfo(cfg.timezone)
    lo, hi = datetime.combine(first, time(), tzinfo=tz), datetime.combine(last + _DAY, time(), tzinfo=tz)
    return [w for y in range(first.year - 1, last.year + 2) for w in windows(cfg, y) if w.start < hi and w.end > lo]


def outside(cfg: Settings, first: date, last: date) -> list[ColumnElement[bool]]:
    """[] or one clause: no event (of any kind: a memorial ceremony is no holiday event either) starting in the
    hours of a day of mourning on the local dates ``first`` to ``last``. A holiday's page, home row, bot button
    and search words add it: Independence Day's eve is Memorial Day until 20:00."""
    on = between(cfg, first, last)
    if not on:
        return []
    starts = or_(
        *(and_(EventRow.start_at >= w.start.astimezone(UTC), EventRow.start_at < w.end.astimezone(UTC)) for w in on)
    )
    return [or_(EventRow.start_at.is_(None), not_(starts))]


def clauses(cfg: Settings, now: datetime, until: datetime | None = None) -> list[ColumnElement[bool]]:
    """[] or one clause: not a party (``genres`` and their sub-genres) starting in a current day's hours (with
    ``until``: in any day's hours up to then)."""
    on = current(cfg, now, until)
    if not on:
        return []
    genres = cfg.enrichment.expand_genres(cfg.mourning.genres)
    party = or_(*(EventRow.genres.contains([g]) for g in genres))  # JSONB containment: the genres GIN index
    starts = or_(
        *(and_(EventRow.start_at >= w.start.astimezone(UTC), EventRow.start_at < w.end.astimezone(UTC)) for w in on)
    )
    return [or_(EventRow.start_at.is_(None), EventRow.genres.is_(None), not_(and_(party, starts)))]


def tag(cfg: Settings, now: datetime) -> str:
    """Empty, or the current days and genres: a home row's cache tag changes when a day's hours begin or end."""
    on = current(cfg, now)
    return json.dumps([[w.key, w.start.isoformat()] for w in on] + [cfg.mourning.genres]) if on else ""
