"""The Israel Basketball Association (ibasketball.co.il, איגוד הכדורסל בישראל): the coming games of the senior
national competitions besides the men's WINNER league, each with its hall and tip-off, from the association's own
fixture lists.

The site is WordPress with SportsPress. Every competition of a season is an ``sp_league`` term whose slug is
"<season year>-<number>" (``/league/2026-2/`` = the National League of 2026-27); the home page's menu links every one
of them, and the highest year it links is the season. A competition page's games table loads its rows from the
SportsPress REST listing ``/wp-json/sportspress/v2/events?order=asc&by=post_date&leagues=<term id>``: with ``by``
it lists the season's coming games (``status`` "future") from the last days on, to the end of the fixture list
(the National League's round 30 on 9.4.2027), 100 a page. A row gives the match page (``link``), the title
("host — guest"), the start (``date``, Israel's wall clock), the round (``stage_id``), the hall (``venues``: a
term id) and, once played, the score (``main_results``). One ``/sportspress/v2/venues?include=`` call names the
halls ("היכל הספורט עין שרה, רח' הדבורנית 11, נהריה": hall, street, town).

A game's hour counts only once the association has set it. The fixture list is loaded with each game at its
round's nominal slot (the home team's usual hour, also on Friday evenings); such a row was never edited since:
its ``modified`` stamp equals its own start (``modified == date`` and ``modified_gmt == date_gmt``). Measured
13.12.2026 on the National League: every row of rounds 19-30 and 3 of round 15-17 are like that (Friday 19:00 /
19:30 slots among them), every scheduled game of rounds 10-14 was edited (a real ``modified`` time, the start
often moved: 18.12 at 12:30). An unedited game is dated only (``time_known`` false), its hour never shown.

The hall's place comes from the config's ``venues`` table (as the site writes the hall; OSM pins, or the site's
street address for the geocoder where OSM has no feature for the hall). A hall in an Arab-society town is skipped
(``skip: true``); a hall the table does not know fails that game only. No price, no ticket link (the association
sells no tickets), no end (the end rule applies).
"""

from __future__ import annotations

import html
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent
from partylinks.parsing import clean_str, zone
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings
from partylinks.scrapers.clubfixtures import Stadium, find_stadium

_SEASON = re.compile(r"/league/(\d{4})-\d+/")
_DASH = " — "  # the site's title: "host — guest"
_FIELDS = "id,date,date_gmt,modified,modified_gmt,link,status,title,venues,main_results,stage_id"


class Competition(BaseModel):
    """One competition the source reads: the number in its term slug ("2" for ``2026-2``), its name, and a title
    suffix for women's games ("(נשים)"), so a women's game never reads as the men's game of the same clubs."""

    number: int
    name: str
    title_suffix: str = ""
    rounds: bool = True  # a league's ``stage_id`` is its round ("מחזור 15"); a cup's is not


class IbbaSettings(SourceSettings):
    site_url: str = "https://ibasketball.co.il"
    events_path: str = "/wp-json/sportspress/v2/events"
    leagues_path: str = "/wp-json/sportspress/v2/leagues"
    venues_path: str = "/wp-json/sportspress/v2/venues"
    per_page: int = 100
    competitions: list[Competition] = Field(default_factory=list)
    # The halls as the site writes them (see the config block); a new one fails its game until added.
    venues: list[Stadium] = Field(default_factory=list)


@dataclass
class Game:
    id: str
    url: str
    start: datetime
    host: str
    guest: str
    venue_id: int | None
    stage: str | None
    time_known: bool
    played: bool


class IbbaScraper(BaseScraper[IbbaSettings]):
    name = "ibba"
    settings_model = IbbaSettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        year = current_season(await self.get_text(s.site_url + "/"))
        if year is None:
            raise ValueError("the home page's menu links no season's competitions")
        slugs = {f"{year}-{c.number}": c for c in s.competitions}
        terms = await self.get_json(
            s.site_url + s.leagues_path, params={"slug": ",".join(slugs), "per_page": 100}, expect=list
        )
        term_ids = {row.get("slug"): row.get("id") for row in terms if isinstance(row, dict)}
        retention = RetentionSettings()
        tz = self.timezone
        found: list[tuple[Competition, Game]] = []
        for slug, comp in slugs.items():
            term = term_ids.get(slug)
            if term is None:
                self.log.info("competition %s (%s) is not on the site this season", slug, comp.name)
                continue
            rows = await self.optional(
                f"competition {slug}",
                self.wp_rows(
                    s.site_url + s.events_path,
                    s.per_page,
                    {"order": "asc", "by": "post_date", "leagues": term, "_fields": _FIELDS},
                ),
            )
            for row in rows or []:
                try:
                    game = parse_game(row, comp, tz)
                except Exception as exc:  # noqa: BLE001 - one bad row must not cost the others
                    self.record_failure(f"game {row.get('id') if isinstance(row, dict) else row!r}", exc)
                    continue
                if game and not game.played:
                    found.append((comp, game))
        found.sort(key=lambda pair: pair[1].start)
        names = await self.venue_names({g.venue_id for _, g in found if g.venue_id is not None})
        no_hall = 0
        for comp, game in found:
            if game.venue_id is None:
                no_hall += 1
                continue
            try:
                event = build_event(game, comp, names.get(game.venue_id), s)
            except Exception as exc:  # noqa: BLE001
                self.record_failure(f"game {game.id}", exc)
                continue
            if event and is_current(event.start_at, event.end_at, retention, tz, time_known=event.time_known):
                yield event
        self.log.info("%d coming games without a hall (not stored)", no_hall)

    async def venue_names(self, ids: set[int]) -> dict[int, str]:
        """``venue id -> name`` for the halls of the coming games (100 per call)."""
        s = self.settings
        out: dict[int, str] = {}
        ordered = sorted(ids)
        for i in range(0, len(ordered), 100):
            chunk = ordered[i : i + 100]
            rows = await self.get_json(
                s.site_url + s.venues_path,
                params={"include": ",".join(map(str, chunk)), "per_page": 100},
                expect=list,
            )
            for row in rows:
                if isinstance(row, dict) and isinstance(row.get("id"), int):
                    out[row["id"]] = html.unescape(str(row.get("name") or ""))
        return out


def current_season(home_html: str) -> int | None:
    """The highest season year the home page's menu links a competition of (``/league/2026-2/`` -> 2026)."""
    years = [int(m.group(1)) for m in _SEASON.finditer(home_html)]
    return max(years) if years else None


def _stamp(value: Any) -> str:
    return str(value or "")[:16]


def parse_game(row: dict[str, Any], comp: Competition, tz: str) -> Game | None:
    """One REST row -> the game; ``None`` for a row without both teams or a start."""
    title = clean_str(html.unescape(str((row.get("title") or {}).get("rendered") or ""))) or ""
    host, sep, guest = title.partition(_DASH.strip())
    host, guest = clean_str(host) or "", clean_str(guest) or ""
    raw = str(row.get("date") or "")
    if not sep or not host or not guest or not raw:
        return None
    start = datetime.fromisoformat(raw).replace(tzinfo=zone(tz))
    # Never edited since the fixture list was loaded: the round's nominal slot, not the game's hour.
    untouched = _stamp(row.get("modified")) == _stamp(raw) and _stamp(row.get("modified_gmt")) == _stamp(
        row.get("date_gmt")
    )
    if untouched:
        start = start.replace(hour=0, minute=0, second=0)
    venues = row.get("venues") or []
    venue = venues[0] if venues and isinstance(venues[0], int) else None
    stage = row.get("stage_id")
    played = bool(row.get("main_results"))  # a score: the game is over
    return Game(
        id=str(row.get("id")),
        url=str(row.get("link") or ""),
        start=start,
        host=host,
        guest=guest,
        venue_id=venue,
        stage=f"מחזור {stage}" if comp.rounds and str(stage or "").isdigit() else None,
        time_known=not untouched,
        played=played,
    )


def build_event(game: Game, comp: Competition, venue: str | None, s: IbbaSettings) -> ScrapedEvent | None:
    """One game -> the event; ``None`` for a game in a hall in an Arab-society town."""
    if not venue:
        raise LookupError(f"venue {game.venue_id} has no name on the site")
    hall: Stadium = find_stadium(venue, s.venues)
    if hall.skip:
        return None
    suffix = comp.title_suffix if comp.title_suffix and "נשים" not in f"{game.host} {game.guest}" else ""
    title = f"{game.host} - {game.guest}" + (f" {suffix}" if suffix else "")
    lines = [" · ".join(x for x in (comp.name, game.stage) if x), f"אולם: {venue}"]
    if not game.time_known:
        lines.append("שעת המשחק טרם נקבעה (לפי אתר איגוד הכדורסל).")
    return ScrapedEvent(
        source=IbbaScraper.name,
        source_event_id=game.id,
        url=game.url or s.site_url,
        title=title,
        description="\n".join(lines),
        start_at=game.start,
        time_known=game.time_known,
        venue_name=hall.venue_name or venue,
        address=hall.address,
        city=hall.city,
        latitude=hall.latitude,
        longitude=hall.longitude,
        # A women's competition's name is no genre: "לנשים" as a site category reads as a women-only event.
        source_genres=["כדורסל"] + ([comp.name] if "נשים" not in comp.name else []),
    )
