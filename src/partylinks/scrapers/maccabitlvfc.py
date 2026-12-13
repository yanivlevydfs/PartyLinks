"""Maccabi Tel Aviv FC (maccabi-tlv.co.il, מכבי תל אביב בכדורגל): the senior team's coming games, home and away,
from the club's own fixtures page.

``/משחקים-ותוצאות/הקבוצה-הבוגרת/לוח-משחקים/`` (WordPress, server-rendered) lists every coming game of the season
as a ``.fixtures-holder`` card: the game's page (``/match/<slug>/``), the competition ("ליגת WINNER", "גביע
המדינה") and round, home or away (``.matchresult Home|Away``), the opponent, the date ("21 דצמ 2026") and the
kick-off with the ground's short name ("20:30 סמי עופר"); a game whose date is not final shows the ground alone and
"מועד לא סופי": it is dated only (``time_known`` false), its hour never invented. One request a run.

The ground's place comes from the config's ``stadiums`` table (OSM pins); Sakhnin's ground is skipped (an
Arab-society town). Tickets are sold on Leaan (the derby's game page links the club's Leaan category, measured
13.12.2026); the page gives no
price and no end: the end rule applies. robots.txt allows the fixtures page (it bars only the filter query
combinations, which are not read).
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import date, time
from urllib.parse import unquote, urlparse

from pydantic import Field
from selectolax.lexbor import LexborHTMLParser, LexborNode

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent
from partylinks.parsing import clean_str
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings
from partylinks.scrapers.clubfixtures import Stadium, find_stadium, kickoff

_MONTHS = {
    "ינו": 1,
    "פבר": 2,
    "מרץ": 3,
    "אפר": 4,
    "מאי": 5,
    "יונ": 6,
    "יול": 7,
    "אוג": 8,
    "ספט": 9,
    "אוק": 10,
    "נוב": 11,
    "דצמ": 12,
}
_DAY = re.compile(r"^(\d{1,2})\s+(\S+)\s+(\d{4})$")
# "20:30 סמי עופר" -> the kick-off and the ground; " בלומפילד" -> the ground alone.
_PLACE = re.compile(r"^(?:(\d{1,2}):(\d{2})\s+)?(.+)$")
_NOT_FINAL = "מועד לא סופי"


class MaccabiTlvSettings(SourceSettings):
    site_url: str = "https://www.maccabi-tlv.co.il"
    fixtures_paths: list[str] = Field(default_factory=lambda: ["/משחקים-ותוצאות/הקבוצה-הבוגרת/לוח-משחקים/"])
    club_name: str = "מכבי תל אביב"
    # The grounds the site names, measured (see the config block).
    stadiums: list[Stadium] = Field(default_factory=list)


@dataclass
class Fixture:
    id: str
    url: str
    competition: str | None
    round: str | None
    home: bool
    club: str
    opponent: str
    day: date
    clock: time | None
    ground: str


class MaccabiTlvScraper(BaseScraper[MaccabiTlvSettings]):
    name = "maccabitlvfc"
    settings_model = MaccabiTlvSettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        fixtures: list[Fixture] = []
        for path in s.fixtures_paths:
            fixtures += parse_fixtures(await self.get_text(s.site_url + path))
        fixtures.sort(key=lambda f: (f.day, f.clock or time(0, 0)))
        self.log.debug("%d coming games", len(fixtures))
        retention = RetentionSettings()
        seen: set[str] = set()
        for fixture in fixtures:
            if fixture.id in seen:
                continue
            seen.add(fixture.id)
            try:
                event = build_event(fixture, s, self.timezone)
            except Exception as exc:  # noqa: BLE001 - one bad game must not cost the others
                self.record_failure(f"game {fixture.id}", exc)
                continue
            if event and is_current(
                event.start_at, event.end_at, retention, self.timezone, time_known=event.time_known
            ):
                yield event


def _text(node: LexborNode | None) -> str:
    return (clean_str(node.text()) or "") if node else ""


def _day(value: str) -> date | None:
    """``"21 דצמ 2026"`` -> 21.12.2026."""
    m = _DAY.match(value.strip())
    if not m or not (month := _MONTHS.get(m.group(2)[:3])):
        return None
    try:
        return date(int(m.group(3)), month, int(m.group(1)))
    except ValueError:
        return None


def _slug(url: str) -> str:
    return unquote(urlparse(url).path).strip("/").rsplit("/", 1)[-1]


def parse_fixtures(page_html: str) -> list[Fixture]:
    """Every game card on a fixtures page (cards without a date or a ground are left out)."""
    fixtures: list[Fixture] = []
    for card in LexborHTMLParser(page_html).css(".fixtures-holder"):
        link = card.css_first("a[href]")
        result = card.css_first(".matchresult")
        location = card.css_first(".location")
        if not link or not result or not location:
            continue
        url = (link.attributes.get("href") or "").strip()
        club = _text(card.css_first(".holder.maccabi"))
        opponent = _text(card.css_first(".holder.notmaccabi"))
        # The card's own children (``css`` would also match the ``.location`` div itself).
        spans = [_text(x) for x in location.iter() if x.tag == "span"]
        day = _day(spans[0]) if spans else None
        place = _PLACE.match(_text(next((x for x in location.iter() if x.tag == "div"), None)))
        if not url or not club or not opponent or not day or not place:
            continue
        not_final = any(_NOT_FINAL in x for x in spans[1:])
        clock = None
        if place.group(1) and not not_final:
            clock = time(int(place.group(1)), int(place.group(2)))
        classes = (result.attributes.get("class") or "").split()
        fixtures.append(
            Fixture(
                id=_slug(url),
                url=url,
                competition=_text(card.css_first(".league-title")) or None,
                round=_text(card.css_first(".round")) or None,
                home="Home" in classes,
                club=club,
                opponent=opponent,
                day=day,
                clock=clock,
                ground=clean_str(place.group(3)) or "",
            )
        )
    return fixtures


def build_event(fixture: Fixture, s: MaccabiTlvSettings, tz: str) -> ScrapedEvent | None:
    """One game -> the event; ``None`` for a game in an Arab-society town."""
    stadium = find_stadium(fixture.ground, s.stadiums)
    if stadium.skip:
        return None
    start, known = kickoff(fixture.day, fixture.clock, tz)
    host, guest = (fixture.club, fixture.opponent) if fixture.home else (fixture.opponent, fixture.club)
    stage = " · ".join(x for x in (fixture.competition, fixture.round) if x)
    lines = [x for x in (stage,) if x]
    if not known:
        lines.append("מועד המשחק עדיין אינו סופי (לפי אתר המועדון).")
    lines.append("כרטיסים: דרך לאן (leaan.co.il), בקישור שבעמוד המשחק באתר המועדון.")
    return ScrapedEvent(
        source=MaccabiTlvScraper.name,
        source_event_id=fixture.id,
        url=fixture.url,
        title=f"{host} - {guest}",
        description="\n".join(lines),
        start_at=start,
        time_known=known,
        venue_name=stadium.venue_name or fixture.ground,
        address=stadium.address,
        city=stadium.city,
        latitude=stadium.latitude,
        longitude=stadium.longitude,
        source_genres=["כדורגל", *([fixture.competition] if fixture.competition else [])],
    )
