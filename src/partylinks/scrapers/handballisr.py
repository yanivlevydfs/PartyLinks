"""The Israel Handball Association (handballisr.co.il, איגוד הכדוריד בישראל): the coming games of the senior
competitions, each with its hall and throw-off, from the association's own fixture lists.

The site is classic ASP. ``/boards.asp`` lists the season's competitions in a table: one row per level ("על",
"לאומית", "ארצית", "נוער", ..., "גביע הליגה"), the men's competitions in one column and the women's in the other,
each a link ``league.asp?LeagueId=<id>&cYear=<season>``. A competition page names its rounds or stages in the
``SelectedGN`` select (a league's "1".."26", a cup's "סיבוב 1", "רבע גמר", "גמר") and shows one of them; every other
one is ``League.asp?LeagueId&cYear&SelectedGN=<value>``, one request each, every round of every stage read (a
postponed game keeps its round). A row of ``#gamesTbl`` gives the date ("15/01/2027, יום ו'"), the hour (empty
when not set: the game is dated only, ``time_known`` false), host, guest, the result ("0-0" until played) and the
hall as the site writes it ("צימרמן החדש- נס ציונה"). A cup tie whose teams are not drawn yet ("-") or whose hall is
not set ("-", "טרם נקבע") is not stored until the site names them.

The hall's place comes from the config's ``venues`` table (measured pins, or the town only where no pin could be
measured); a hall in an Arab-society town is skipped (``skip: true``), a hall the table does not know fails that
game only. No price, no ticket link (the association sells no tickets), no game page, no end (the end rule).
"""

from __future__ import annotations

import html
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import date, time
from urllib.parse import parse_qs, urlparse

from pydantic import BaseModel, Field
from selectolax.lexbor import LexborHTMLParser, LexborNode

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent
from partylinks.parsing import clean_str
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings
from partylinks.scrapers.clubfixtures import Stadium, find_stadium, kickoff

_DATE = re.compile(r"(\d{1,2})/(\d{1,2})/(\d{4})")
_CLOCK = re.compile(r"\b(\d{1,2}):(\d{2})\b")
_UNSET = {"", "-", "טרם נקבע"}  # a team or hall the site has not set yet


class Competition(BaseModel):
    """One competition of the boards page: its id, name, level row and whether it is in the women's column."""

    id: int
    name: str
    level: str
    women: bool = False


class HandballSettings(SourceSettings):
    site_url: str = "https://handballisr.co.il"
    boards_path: str = "/boards.asp"
    league_path: str = "/league.asp?LeagueId={id}&cYear={season}"
    round_path: str = "/League.asp?LeagueId={id}&cYear={season}&SelectedGN={round}"
    # The boards page's level rows that are read (the senior competitions); the youth rows are not.
    levels: list[str] = Field(default_factory=list)
    women_suffix: str = "(נשים)"
    # The halls as the site writes them (see the config block); a new one fails its game until added.
    venues: list[Stadium] = Field(default_factory=list)


@dataclass
class Game:
    id: str
    url: str
    day: date
    clock: time | None
    host: str
    guest: str
    hall: str
    stage: str | None
    played: bool


def _text(node: LexborNode | None) -> str:
    """A cell's text, spaces collapsed (the site writes "הפועל   אשדוד", 'מקיף י"א  חדש אשדוד')."""
    if node is None:
        return ""
    return " ".join((clean_str(html.unescape(node.text(separator=" "))) or "").split())


def parse_boards(page_html: str, levels: list[str]) -> tuple[int | None, list[Competition]]:
    """The season (``cYear``) and the competitions of the wanted level rows, men's column then women's."""
    tree = LexborHTMLParser(page_html)
    season: int | None = None
    comps: list[Competition] = []
    for row in tree.css("#tbl_boards tr"):
        level = _text(row.css_first("td.boards_lvl"))
        if not level or level not in levels:
            continue
        cells = [td for td in row.css("td") if "boards_g" in (td.attributes.get("class") or "")]
        for column, cell in enumerate(cells[:2]):
            for link in cell.css("a[href]"):
                query = parse_qs(urlparse(html.unescape(link.attributes.get("href") or "")).query)
                lid, year = (query.get("LeagueId") or [""])[0], (query.get("cYear") or [""])[0]
                if not lid.isdigit():
                    continue
                if year.isdigit():
                    season = max(season or 0, int(year))
                comps.append(Competition(id=int(lid), name=_text(link), level=level, women=column == 1))
    return season, comps


def rounds(page_html: str) -> list[tuple[str, str]]:
    """Every (value, label) of a competition page's round / stage select."""
    tree = LexborHTMLParser(page_html)
    return [
        (value, _text(option))
        for option in tree.css("select#SelectedGN option")
        if (value := (option.attributes.get("value") or "").strip())
    ]


def stage_label(label: str) -> str | None:
    """A league's round "14" -> "מחזור 14"; a cup's stage ("רבע גמר") as written."""
    label = label.strip()
    if not label:
        return None
    return f"מחזור {label}" if label.isdigit() else label


def parse_round(page_html: str, comp: Competition, round_value: str, stage: str | None, url: str) -> list[Game]:
    """The rows of a round's ``#gamesTbl``: every game with a date and both teams (a tie not drawn is left out)."""
    games: list[Game] = []
    table = LexborHTMLParser(page_html).css_first("#gamesTbl")
    if table is None:
        return games
    for row in table.css("tr"):
        cells = row.css("td")
        if len(cells) < 6:
            continue
        for extra in cells[0].css(".mobileOnly"):
            extra.decompose()
        found = _DATE.search(_text(cells[0]))
        host = _text(cells[2].css_first(".deskOnly") or cells[2])
        guest, result, hall = _text(cells[3]), _text(cells[4]), _text(cells[5])
        if not found or host in _UNSET or guest in _UNSET:
            continue
        day = date(int(found.group(3)), int(found.group(2)), int(found.group(1)))
        clock = _CLOCK.search(_text(cells[1]))
        games.append(
            Game(
                id=f"{comp.id}-{round_value}-{host}-{guest}",
                url=url,
                day=day,
                clock=time(int(clock.group(1)), int(clock.group(2))) if clock else None,
                host=host,
                guest=guest,
                hall=hall,
                stage=stage,
                played=result.replace(" ", "") not in ("", "0-0"),
            )
        )
    return games


def build_event(game: Game, comp: Competition, s: HandballSettings, tz: str) -> ScrapedEvent | None:
    """One game -> the event; ``None`` for a game in a hall in an Arab-society town."""
    hall: Stadium = find_stadium(game.hall, s.venues)
    if hall.skip:
        return None
    start, known = kickoff(game.day, game.clock, tz)
    title = f"{game.host} - {game.guest}" + (f" {s.women_suffix}" if comp.women else "")
    lines = [" · ".join(x for x in ("כדוריד", comp.name, game.stage) if x), f"אולם: {game.hall}"]
    if not known:
        lines.append("שעת המשחק טרם נקבעה (לפי אתר איגוד הכדוריד).")
    return ScrapedEvent(
        source=HandballScraper.name,
        source_event_id=game.id,
        url=game.url,
        title=title,
        description="\n".join(lines),
        start_at=start,
        time_known=known,
        venue_name=hall.venue_name or game.hall,
        address=hall.address,
        city=hall.city,
        latitude=hall.latitude,
        longitude=hall.longitude,
        # A women's competition's name is no genre: "נשים" as a site category reads as a women-only event.
        source_genres=["כדוריד"] + ([comp.name] if not comp.women and "נשים" not in comp.name else []),
    )


class HandballScraper(BaseScraper[HandballSettings]):
    name = "handballisr"
    settings_model = HandballSettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        season, comps = parse_boards(await self.get_text(s.site_url + s.boards_path), s.levels)
        if season is None or not comps:
            raise ValueError("the boards page lists no competition of the configured levels")
        tz = self.timezone
        retention = RetentionSettings()
        found: list[tuple[Competition, Game]] = []
        for comp in comps:
            page = await self.optional(
                f"competition {comp.id}", self.get_text(s.site_url + s.league_path.format(id=comp.id, season=season))
            )
            if not page:
                continue
            for value, label in rounds(page):
                url = s.site_url + s.round_path.format(id=comp.id, season=season, round=value)
                body = await self.optional(f"competition {comp.id} round {value}", self.get_text(url))
                if not body:
                    continue
                try:
                    games = parse_round(body, comp, value, stage_label(label), url)
                except Exception as exc:  # noqa: BLE001 - one bad round must not cost the others
                    self.record_failure(f"competition {comp.id} round {value}", exc)
                    continue
                found += [(comp, g) for g in games if not g.played]
        found.sort(key=lambda pair: (pair[1].day, pair[1].clock or time(0)))
        unset = 0
        for comp, game in found:
            if game.hall in _UNSET:
                unset += 1
                continue
            try:
                event = build_event(game, comp, s, tz)
            except Exception as exc:  # noqa: BLE001
                self.record_failure(f"game {game.id}", exc)
                continue
            if event and is_current(event.start_at, event.end_at, retention, tz, time_known=event.time_known):
                yield event
        self.log.info("%d coming games without a hall yet (not stored)", unset)
