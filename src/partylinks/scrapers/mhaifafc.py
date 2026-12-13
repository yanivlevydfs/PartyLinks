"""Maccabi Haifa FC (mhaifafc.com, מכבי חיפה): the senior team's coming games, home and away, from the club's
own fixtures page.

``/matches`` is a Next.js page whose server state (the ``self.__next_f`` flight rows) holds every coming game of
the season as the club's CMS (Strapi) gives it: the game's id (its page is ``/matches/<id>``), the host and guest
teams, the competition (``leagueName``: "ליגת העל", "גביע המדינה"; ``stageName``: "גביע המדינה ווינר-סיבוב ח'"),
the kick-off (``gameTime``, UTC), whether that date is final (``isFinalGameDate``), the ground's short name
(``gameLocation``: "סמי עופר", "שלמה ביטוח", "בראל") and, when on sale, the tickets link (``gameTickets``: the
club's Roboticket shop, tickets.mhaifafc.com). One request a run.

A game whose date is not final carries a placeholder kick-off (20:00 on the round's Saturday): it is dated only
(``time_known`` false), its hour never invented. The ground's place comes from the config's ``stadiums`` table
(OSM pins); Sakhnin's ground is skipped (an Arab-society town). The site gives no price (the shop's pages are
closed to robots) and no end: the end rule applies. robots.txt allows everything (13.12.2026).
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from pydantic import Field

from partylinks.config import RetentionSettings
from partylinks.models import ScrapedEvent
from partylinks.parsing import clean_str, zone
from partylinks.retention import is_current
from partylinks.scrapers.base import BaseScraper, SourceSettings
from partylinks.scrapers.clubfixtures import Stadium, find_stadium, kickoff

_FLIGHT = re.compile(r'self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)')
# One row of the decoded flight data: ``5a:{"id":9985,"gameTime":...}``.
_ROW = re.compile(r"^([0-9a-f]+):([\[{].*)$")
_REF = re.compile(r"^\$([0-9a-f]+)$")


class MHaifaSettings(SourceSettings):
    site_url: str = "https://www.mhaifafc.com"
    matches_path: str = "/matches"
    game_path: str = "/matches/{id}"
    # The grounds the site names, measured (see the config block).
    stadiums: list[Stadium] = Field(default_factory=list)


@dataclass
class Game:
    id: str
    host: str
    guest: str
    league: str | None
    stage: str | None
    start: datetime  # aware, UTC
    final: bool
    location: str | None
    ticket_link: str | None


class MHaifaScraper(BaseScraper[MHaifaSettings]):
    name = "mhaifafc"
    settings_model = MHaifaSettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        s = self.settings
        games = sorted(parse_games(await self.get_text(s.site_url + s.matches_path)), key=lambda g: g.start)
        self.log.debug("%d coming games", len(games))
        retention = RetentionSettings()
        for game in games:
            try:
                event = build_event(game, s, self.timezone)
            except Exception as exc:  # noqa: BLE001 - one bad game must not cost the others
                self.record_failure(f"game {game.id}", exc)
                continue
            if event and is_current(
                event.start_at, event.end_at, retention, self.timezone, time_known=event.time_known
            ):
                yield event


def _flight_rows(page_html: str) -> dict[str, Any]:
    """The page's flight data as its numbered rows (``{"5a": {...}}``)."""
    text = ""
    for raw in _FLIGHT.findall(page_html):
        try:
            text += json.loads(raw)
        except ValueError:
            continue
    rows: dict[str, Any] = {}
    for line in text.split("\n"):
        if m := _ROW.match(line):
            try:
                rows[m.group(1)] = json.loads(m.group(2))
            except ValueError:
                continue
    return rows


def _resolve(value: Any, rows: dict[str, Any], depth: int = 0) -> Any:
    """Follow the rows' ``"$5a"`` references, a few levels deep."""
    if depth > 6:
        return value
    if isinstance(value, str) and (m := _REF.match(value)) and m.group(1) in rows:
        return _resolve(rows[m.group(1)], rows, depth + 1)
    if isinstance(value, dict):
        return {k: _resolve(v, rows, depth + 1) for k, v in value.items()}
    if isinstance(value, list):
        return [_resolve(v, rows, depth + 1) for v in value]
    return value


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _start(value: Any) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def parse_games(page_html: str) -> list[Game]:
    """Every game the fixtures page holds, once each (the page repeats them in its header and its list)."""
    rows = _flight_rows(page_html)
    games: dict[str, Game] = {}
    for row in rows.values():
        if not isinstance(row, dict) or "gameDetails" not in row or "hostTeam" not in row:
            continue
        item = _resolve(row, rows)
        ident = str(item.get("id") or "").strip()
        details = _dict(item.get("gameDetails"))
        host = clean_str(_dict(item.get("hostTeam")).get("teamName"))
        guest = clean_str(_dict(item.get("guestTeam")).get("teamName"))
        start = _start(details.get("gameTime"))
        if not ident or ident in games or not host or not guest or not start:
            continue
        stage = _dict(_dict(details.get("leagueStage")).get("league"))
        tickets = _dict(item.get("gameTickets"))
        link = clean_str(tickets.get("ticketLink")) if tickets.get("availableTickets") else None
        games[ident] = Game(
            id=ident,
            host=host,
            guest=guest,
            league=clean_str(stage.get("leagueName")) or None,
            stage=clean_str(_dict(item.get("leagueStageBySession")).get("stageName")) or None,
            start=start,
            final=details.get("isFinalGameDate") is True,
            location=clean_str(details.get("gameLocation")) or None,
            ticket_link=link or None,
        )
    return list(games.values())


def build_event(game: Game, s: MHaifaSettings, tz: str) -> ScrapedEvent | None:
    """One game -> the event; ``None`` for a game in an Arab-society town."""
    stadium = find_stadium(game.location, s.stadiums)
    if stadium.skip:
        return None
    local = game.start.astimezone(zone(tz))
    start, known = kickoff(local.date(), local.time() if game.final else None, tz)
    lines = [x for x in (game.stage or game.league,) if x]
    if not game.final:
        lines.append("מועד המשחק עדיין אינו סופי (לפי אתר המועדון).")
    if game.ticket_link:
        lines.append("כרטיסים: בקופת המועדון, tickets.mhaifafc.com")
    url = s.site_url + s.game_path.format(id=game.id)
    return ScrapedEvent(
        source=MHaifaScraper.name,
        source_event_id=game.id,
        url=url,
        title=f"{game.host} - {game.guest}",
        description="\n".join(lines) or None,
        start_at=start,
        time_known=known,
        venue_name=stadium.venue_name or game.location,
        address=stadium.address,
        city=stadium.city,
        latitude=stadium.latitude,
        longitude=stadium.longitude,
        source_genres=["כדורגל", *([game.league] if game.league else [])],
        extra={"purchase_url": game.ticket_link} if game.ticket_link else {},
    )
