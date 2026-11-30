"""site.hero_titles (GET /site → hero_titles, web/src/pages/Home.tsx heroTitle): every hour of the week has a headline."""

from partylinks.config import get_settings

DAYS = ["sun", "mon", "tue", "wed", "thu", "fri", "sat"]


def _match(day: int, hour: int) -> str | None:
    for r in get_settings().site.hero_titles:
        wraps = r.end <= r.start
        inside = (hour >= r.start or hour < r.end) if wraps else r.start <= hour < r.end
        begun = (day + 6) % 7 if wraps and hour < r.end else day
        if inside and (not r.days or DAYS[begun] in r.days):
            return r.he
    return None


def test_every_hour_has_a_title() -> None:
    assert all(_match(d, h) for d in range(7) for h in range(24))


def test_weekend_runs_thursday_morning_to_saturday_morning() -> None:
    weekend = _match(4, 5)
    assert weekend and _match(5, 23) == weekend and _match(6, 4) == weekend
    assert _match(6, 5) != weekend and _match(4, 4) != weekend
