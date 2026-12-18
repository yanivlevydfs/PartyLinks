"""The Israel Football Association (football.org.il, ההתאחדות לכדורגל בישראל): the coming games of the senior
competitions, each with its ground and kick-off, from the association's own fixture lists.

The site is ASP.NET behind Cloudflare (a plain client gets 403; Chrome's TLS passes: ``http.impersonate``). Every
competition page (``/leagues/league/?league_id=``, ``/national-cup/?national_cup_id=``,
``/totocup/priemerleague/?league_id=``) names its stages in ``#ddlBoxes`` (a box = a stage: "סבב 2", "פלייאוף
עליון", "סיבוב ח", "בית א'"; each with its first and last round) and loads each round's game list from an
``.asmx`` call that answers XML around an HTML table:

* leagues: ``/Components.asmx/LeagueGamesList?league_id&season_id&box&round_id`` where ``box`` is the games
  table's ``data-table-index`` (10 = the regular season; a play-off has its own table, titled like its box);
* the State Cups: ``/Components.asmx/NatCupAllTables?national_cup_id&season_id&box&round_id`` (rounds past the
  box's ``data-last-exist-round`` are not drawn yet);
* the Toto Cups: ``/Components.asmx/TotoCup_AllTables?league_id&season_id&box&round_id``.

Every round of every stage is read (a postponed game keeps its round), one request each. A row gives the date,
host and guest, the ground as the site writes it ("ירושלים אצטדיון טדי") and the kick-off ("טרם נקבע" = not set:
the game is dated only, ``time_known`` false); a played game has its result and, sometimes, a game page. A round
not yet scheduled lists no ground (the round's nominal date only): such a game is not stored until the site gives
its ground. A bye ("חופשית") is no game. The national teams' pages list their games with the stadium column empty
until it is set; a home game with a stadium is read (its page gives the kick-off).

The ground's place comes from the config's ``stadiums`` table (OSM pins); a ground in an Arab-society town is
skipped (``skip: true``), a ground the table does not know fails that game only. The season is the one the home
page's menu links each competition to. Team names are the site's short forms ("הפועל ת\"א"), spelled out with the
config's ``abbreviations``. No price and no ticket link on the site; no end (the end rule applies).
"""

from __future__ import annotations

import html
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Literal
from urllib.parse import parse_qs, urljoin, urlparse

from pydantic import BaseModel, Field
from selectolax.lexbor import LexborHTMLParser, LexborNode

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent
from partylinks.parsing import clean_str, zone
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings
from partylinks.scrapers.clubfixtures import Stadium, find_stadium, kickoff

Kind = Literal["league", "cup", "toto"]

_PAGE = {
    "league": "/leagues/league/?league_id={id}&season_id={season}",
    "cup": "/national-cup/?national_cup_id={id}&season_id={season}",
    "toto": "/totocup/priemerleague/?league_id={id}&season_id={season}",
}
# The menu link that names a competition's current season.
_MENU = {
    "league": re.compile(r"/leagues/league/\?league_id=(\d+)&(?:amp;)?season_id=(\d+)"),
    "cup": re.compile(r"/national-cup/\?national_cup_id=(\d+)&(?:amp;)?season_id=(\d+)"),
    "toto": re.compile(r"/totocup/priemerleague/\?league_id=(\d+)&(?:amp;)?season_id=(\d+)"),
}
_ROUND_CALL = {
    "league": "/Components.asmx/LeagueGamesList?league_id={id}&season_id={season}&box={box}&round_id={round}"
    "&componentTitle=",
    "cup": "/Components.asmx/NatCupAllTables?national_cup_id={id}&season_id={season}&box={box}&round_id={round}",
    "toto": "/Components.asmx/TotoCup_AllTables?league_id={id}&season_id={season}&box={box}&round_id={round}",
}
_HTML_DATA = re.compile(r"<HtmlData>(.*?)</HtmlData>", re.DOTALL)
_DATE = re.compile(r"(\d{1,2})/(\d{1,2})/(\d{4})")
_CLOCK = re.compile(r"\b(\d{1,2}):(\d{2})\b")
_BYE = "חופשית"
_NATIONAL = "ישראל"


class Competition(BaseModel):
    """One competition the source reads: its kind, the site's id, and a title suffix (women's games: "(נשים)",
    so a women's game never reads as the men's game of the same clubs)."""

    kind: Kind
    id: int
    name: str
    title_suffix: str = ""


class NationalTeam(BaseModel):
    id: int
    name: str
    title_suffix: str = ""


class IfaSettings(SourceSettings):
    site_url: str = "https://www.football.org.il"
    competitions: list[Competition] = Field(default_factory=list)
    national_teams: list[NationalTeam] = Field(default_factory=list)
    # The grounds as the site writes them (see the config block); a new one fails its game until added.
    stadiums: list[Stadium] = Field(default_factory=list)
    # The site's short forms in team names, spelled out ('ת"א' -> "תל אביב"); whole words only.
    abbreviations: dict[str, str] = Field(default_factory=dict)
    # A team the site names otherwise than the clubs' sites and OGO do, as they name it (whole name, before the
    # abbreviations): one spelling lets dedup join the listings.
    team_names: dict[str, str] = Field(default_factory=dict)


@dataclass
class Stage:
    box: str
    title: str
    first: int
    last: int


@dataclass
class Game:
    id: str
    url: str
    day: date
    host: str
    guest: str
    ground: str
    clock: time | None
    played: bool
    stage: str | None = None


class IfaScraper(BaseScraper[IfaSettings]):
    name = "ifa"
    settings_model = IfaSettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        seasons = menu_seasons(await self.get_text(s.site_url + "/"))
        retention = RetentionSettings()
        today = datetime.now(zone(self.timezone)).date()
        unscheduled = 0
        for comp in s.competitions:
            season = seasons.get((comp.kind, comp.id))
            if season is None:
                self.record_failure(f"{comp.kind} {comp.id}", LookupError("the home page's menu no longer links it"))
                continue
            page_url = s.site_url + _PAGE[comp.kind].format(id=comp.id, season=season)
            page = await self.optional(f"{comp.kind} {comp.id} page", self.get_text(page_url))
            if page is None:
                continue
            games: list[Game] = []
            for stage, rnd in rounds(page, comp.kind):
                call = s.site_url + _ROUND_CALL[comp.kind].format(id=comp.id, season=season, box=stage.box, round=rnd)
                body = await self.optional(f"{comp.kind} {comp.id} {stage.title} round {rnd}", self.get_text(call))
                if body is None:
                    continue
                prefix = f"{comp.kind}{comp.id}-{season}-{stage.box}-{rnd}"
                games += parse_round(round_html(body), prefix, page_url, stage_label(comp.kind, stage, rnd))
            games.sort(key=lambda g: (g.day, g.clock or time(0, 0)))
            seen: set[str] = set()
            for game in games:
                if game.id in seen or game.played or game.day < today:
                    continue
                seen.add(game.id)
                if not game.ground:
                    unscheduled += 1
                    continue
                try:
                    event = build_event(game, comp.name, comp.title_suffix, s, self.timezone)
                except Exception as exc:  # noqa: BLE001 - one bad game must not cost the others
                    self.record_failure(f"game {game.id}", exc)
                    continue
                if event and is_current(
                    event.start_at, event.end_at, retention, self.timezone, time_known=event.time_known
                ):
                    yield event
        for team in s.national_teams:
            page_url = f"{s.site_url}/national-team/?national_team_id={team.id}"
            page = await self.optional(f"national team {team.id}", self.get_text(page_url))
            if page is None:
                continue
            for game in parse_national_games(page, s.site_url):
                if game.played or game.day < today or game.host != _NATIONAL:
                    continue
                if not game.ground:
                    unscheduled += 1
                    continue
                detail = await self.optional(f"national game {game.id}", self.get_text(game.url))
                game.clock = national_kickoff(detail or "", game.day)
                try:
                    event = build_event(game, team.name, team.title_suffix, s, self.timezone)
                except Exception as exc:  # noqa: BLE001
                    self.record_failure(f"game {game.id}", exc)
                    continue
                if event and is_current(
                    event.start_at, event.end_at, retention, self.timezone, time_known=event.time_known
                ):
                    yield event
        self.log.info("%d coming games without a ground yet (not stored)", unscheduled)


def menu_seasons(home_html: str) -> dict[tuple[Kind, int], int]:
    """``(kind, id) -> season_id`` from the home page's menu links (the highest season a competition links to)."""
    seasons: dict[tuple[Kind, int], int] = {}
    for kind, pattern in _MENU.items():
        for m in pattern.finditer(home_html):
            key = (kind, int(m.group(1)))
            seasons[key] = max(seasons.get(key, 0), int(m.group(2)))  # type: ignore[index]
    return seasons


def _text(node: LexborNode | None) -> str:
    return (clean_str(node.text()) or "") if node else ""


def _int(value: str | None) -> int | None:
    return int(value) if value and value.strip().lstrip("-").isdigit() else None


def rounds(page_html: str, kind: Kind) -> list[tuple[Stage, int]]:
    """Every (stage, round) a competition page offers. A league's box is its games table's index: the play-off
    tables carry their box's title, the regular-season table ("רשימת משחקים", index 10) the remaining boxes."""
    tree = LexborHTMLParser(page_html)
    boxes: list[tuple[str, str, int, int, int | None]] = []
    for option in tree.css("#ddlBoxes option"):
        a = option.attributes
        first, last = _int(a.get("data-min-round")), _int(a.get("data-max-round"))
        if first is None or last is None:
            continue
        boxes.append((a.get("value") or "", _text(option), first, last, _int(a.get("data-last-exist-round"))))
    out: list[tuple[Stage, int]] = []
    if kind != "league":
        for value, title, first, last, drawn in boxes:
            stage = Stage(value, title, first, min(last, drawn) if drawn is not None else last)
            out += [(stage, r) for r in range(stage.first, stage.last + 1)]
        return out
    tables = [
        (t.attributes.get("data-table-index") or "", clean_str(t.attributes.get("data-table-title")) or "")
        for t in tree.css("section.league-game-table")
    ]
    titled = {title for _, title in tables}
    for index, title in tables:
        own = [b for b in boxes if b[1] == title] or [b for b in boxes if b[1] not in titled]
        for _, box_title, first, last, _drawn in own:
            stage = Stage(index, box_title, first, last)
            out += [(stage, r) for r in range(first, last + 1)]
    return out


def stage_label(kind: Kind, stage: Stage, rnd: int) -> str:
    """A league game's round ("מחזור 15", "פלייאוף עליון · מחזור 30"); a cup's stage is its box ("סיבוב ח")."""
    if kind != "league":
        return stage.title
    return f"{stage.title} · מחזור {rnd}" if "פלייאוף" in stage.title else f"מחזור {rnd}"


def round_html(body: str) -> str:
    """The HTML table inside an ``.asmx`` answer (XML with the table escaped in ``<HtmlData>``)."""
    m = _HTML_DATA.search(body)
    return html.unescape(m.group(1)) if m else ""


def _day(value: str) -> date | None:
    m = _DATE.search(value)
    if not m:
        return None
    try:
        return date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    except ValueError:
        return None


def _cell(col: LexborNode) -> str:
    """A table cell's text without its screen-reader label (``<span class='sr-only'>מגרש</span>``)."""
    parts = [
        x
        for x in col.iter(include_text=True)
        if not (x.tag == "span" and "sr-only" in (x.attributes.get("class") or ""))
    ]
    return clean_str(" ".join(x.text() for x in parts)) or ""


def parse_round(table_html: str, prefix: str, page_url: str, stage: str | None = None) -> list[Game]:
    """Every game row of one round's table (rows without a date or both teams are left out, a bye too)."""
    games: list[Game] = []
    for row in LexborHTMLParser(table_html).css(".table_row"):
        cols = [c for c in row.iter() if "table_col" in (c.attributes.get("class") or "")]
        teams = [_text(t).rstrip("-").strip() for t in row.css(".team-name-text")]
        day = _day(_text(row.css_first(".game-date")))
        if len(cols) < 5 or len(teams) != 2 or not all(teams) or day is None or _BYE in teams:
            continue
        ground, hour, result = _cell(cols[2]), _cell(cols[3]), _cell(cols[4])
        clock = _CLOCK.search(hour)
        href = row.attributes.get("href")
        team1, team2 = row.attributes.get("data-team1") or teams[0], row.attributes.get("data-team2") or teams[1]
        games.append(
            Game(
                id=f"{prefix}-{team1}-{team2}",
                url=urljoin(page_url, href) if href else page_url,
                day=day,
                host=teams[0],
                guest=teams[1],
                ground=ground,
                clock=time(int(clock.group(1)), int(clock.group(2))) if clock else None,
                played=bool(re.search(r"\d", result)),
                stage=stage,
            )
        )
    return games


def parse_national_games(page_html: str, site_url: str) -> list[Game]:
    """A national team's coming and past games: date, stage, "host - guest", stadium, result."""
    games: list[Game] = []
    for row in LexborHTMLParser(page_html).css("a.table_row[href*='national-team-game']"):
        cols = [c for c in row.iter() if "table_col" in (c.attributes.get("class") or "")]
        if len(cols) < 5:
            continue
        day = _day(_cell(cols[0]))
        host, _, guest = _cell(cols[2]).partition(" - ")
        game_id = (parse_qs(urlparse(row.attributes.get("href") or "").query).get("game_id") or [""])[0]
        if day is None or not host or not guest or not game_id:
            continue
        games.append(
            Game(
                id=f"national-{game_id}",
                url=urljoin(site_url + "/", row.attributes.get("href") or ""),
                day=day,
                host=host.strip(),
                guest=guest.strip(),
                ground=_cell(cols[3]),
                clock=None,
                played=bool(re.search(r"\d", _cell(cols[4]))),
                stage=_cell(cols[1]) or None,
            )
        )
    return games


def national_kickoff(game_html: str, day: date) -> time | None:
    """The kick-off on a national game's page (``.game-time``: "28/03/2027", "21:45"), for that date only."""
    tree = LexborHTMLParser(game_html or "<html></html>")
    stamp, clock = _text(tree.css_first(".game-time .date")), _CLOCK.search(_text(tree.css_first(".game-time .time")))
    if _day(stamp) != day or not clock:
        return None
    return time(int(clock.group(1)), int(clock.group(2)))


def full_name(team: str, abbreviations: dict[str, str], team_names: dict[str, str] | None = None) -> str:
    """'הפועל ת"א' -> "הפועל תל אביב": each whole word spelled out; the config's name for the whole team when it
    has one, as the site writes it ('הפועל ק"ש') or spelled out ("עירוני דורות טבריה")."""
    key = " ".join(team.split())
    spelled = " ".join(abbreviations.get(w, w) for w in key.split()) or team
    names = team_names or {}
    return names.get(key) or names.get(spelled) or spelled


def build_event(game: Game, competition: str, suffix: str, s: IfaSettings, tz: str) -> ScrapedEvent | None:
    """One game -> the event; ``None`` for a game at a ground in an Arab-society town."""
    stadium: Stadium = find_stadium(game.ground, s.stadiums)
    if stadium.skip:
        return None
    start, known = kickoff(game.day, game.clock, tz)
    host, guest = (full_name(x, s.abbreviations, s.team_names) for x in (game.host, game.guest))
    title = f"{host} - {guest}" + (f" {suffix}" if suffix else "")
    stage = " · ".join(x for x in (competition, game.stage) if x)
    lines = [stage, f"מגרש: {game.ground}"]
    if not known:
        lines.append("שעת המשחק טרם נקבעה (לפי אתר ההתאחדות לכדורגל).")
    return ScrapedEvent(
        source=IfaScraper.name,
        source_event_id=game.id,
        url=game.url,
        title=title,
        description="\n".join(lines),
        start_at=start,
        time_known=known,
        # A ground the site names by its town only ("רעננה": Hapoel Ra'anana's women, every home game) is no venue's name.
        venue_name=stadium.venue_name or (None if game.ground == stadium.city else game.ground),
        address=stadium.address,
        city=stadium.city,
        latitude=stadium.latitude,
        longitude=stadium.longitude,
        # A women's competition's name is no genre: "לנשים" as a site category reads as a women-only event.
        source_genres=["כדורגל"] + ([competition] if "נשים" not in competition else []),
    )
