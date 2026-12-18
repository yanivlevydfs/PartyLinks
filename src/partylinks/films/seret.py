"""seret.co.il, Israel's film listings site: its "new in cinemas" list dates the films no chain dates.

``/movies/newmovies.asp`` (windows-1255) lists every film in Israel's cinemas in its first four weeks, each a
card: the film page ``s_movies.asp?MID=<id>``, the Hebrew and English titles, one genre and the week it plays
("מציג שבוע ראשון", "מציג שבוע 2"...; 30.11.2026: 29 films). Lev's, HOT's and the cinematheques' films are on
it too ("לראות את הכל", "וולפגנג", "לאן"), which none of them dates. A film's page adds its premiere in Israel
("בכורה" 26/11/2026; a re-release's: Shrek, MID 505, "5/11/2026") and its genres (JSON-LD ``genre``).

A dating source only, never events. One list request per ``films.seret_hours``, then one page per film not yet
read, ``films.seret_delay_seconds`` apart. robots.txt allows both paths.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import date, timedelta

import httpx
from selectolax.lexbor import LexborHTMLParser

from partylinks.films.config import FilmsSettings

log = logging.getLogger(__name__)

ENCODING = "windows-1255"
_MID = re.compile(r"[?&]MID=(\d+)", re.IGNORECASE)
_WEEK = re.compile(r"שבוע\s+(ראשון|\d+)")
_PREMIERE = re.compile(r">\s*בכורה\s*</span>\s*<span[^>]*>\s*(\d{1,2})/(\d{1,2})/(\d{4})\s*<")
_LD_JSON = re.compile(r'<script type="application/ld\+json">(.*?)</script>', re.DOTALL)
# A premiere this far from the list's week is another release's (an old page): the week's date stands.
_PREMIERE_SLACK = timedelta(days=35)


@dataclass(frozen=True)
class Listed:
    """One card of the list."""

    mid: int
    title: str
    english: str | None
    week: int  # 1 = its first week in cinemas
    genres: tuple[str, ...] = ()


@dataclass
class Film:
    """A film as the tables keep it: the list's card, its page's premiere and genres."""

    mid: int
    title: str
    english: str | None
    released: date
    genres: list[str] = field(default_factory=list)


def decode(body: bytes) -> str:
    return body.decode(ENCODING, errors="replace")


def release_week(today: date) -> date:
    """The Thursday Israel's cinema week started on (films open on Thursdays)."""
    return today - timedelta(days=(today.weekday() - 3) % 7)


def parse_list(page_html: str) -> list[Listed]:
    """The list's cards; one without a film link, title or week is skipped."""
    found: list[Listed] = []
    for card in LexborHTMLParser(page_html).css("div.picAndDataCont"):
        notice, link = card.css_first(".noticetxt"), card.css_first("a.TitGreen16")
        week = _WEEK.search(notice.text(strip=True)) if notice else None
        mid = _MID.search(link.attributes.get("href") or "") if link else None
        title = (link.attributes.get("title") or link.text(strip=True)).strip() if link else ""
        if not week or not mid or not title:
            continue
        english = next((d.attributes.get("title") for d in card.css("div.truncate") if d.attributes.get("title")), None)
        genre = card.css_first('div[title="ז\'אנר"]')
        found.append(
            Listed(
                mid=int(mid.group(1)),
                title=title,
                english=(english or "").strip() or None,
                week=1 if week.group(1) == "ראשון" else int(week.group(1)),
                genres=(genre.text(strip=True),) if genre and genre.text(strip=True) else (),
            )
        )
    return found


def parse_movie(page_html: str) -> tuple[date | None, list[str], str | None]:
    """A film page -> (its premiere in Israel, its genres, its full English title); what is missing is None / []."""
    premiere = None
    if m := _PREMIERE.search(page_html):
        try:
            premiere = date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        except ValueError:
            premiere = None
    genres: list[str] = []
    english = None
    for block in _LD_JSON.findall(page_html):
        try:
            data = json.loads(block)
        except ValueError:
            continue
        for node in data.get("@graph", [data]) if isinstance(data, dict) else []:
            if isinstance(node, dict) and node.get("@type") == "Movie":
                raw = node.get("genre")
                genres = [g for g in (raw if isinstance(raw, list) else [raw]) if isinstance(g, str) and g]
                english = node.get("alternateName") if isinstance(node.get("alternateName"), str) else None
    return premiere, genres, english


def dated(card: Listed, today: date, premiere: date | None) -> date:
    """The card's release: its page's premiere when it is this release's, else its week's Thursday."""
    week_start = release_week(today) - timedelta(weeks=card.week - 1)
    return premiere if premiere and abs(premiere - week_start) <= _PREMIERE_SLACK else week_start


def fetch(
    cfg: FilmsSettings,
    known: set[int],
    today: date,
    stop: threading.Event | None = None,
    client: httpx.Client | None = None,
    proxy: str | None = None,
) -> list[Film]:
    """The list's films, each dated; the pages of films in ``known`` (already read) are not asked again, and
    those films carry no genres (the stored ones stand).

    Raises httpx.HTTPError when the list itself fails; a film page that fails dates its film by its week.
    ``proxy``: the route asked through (Cloudflare refuses Railway's own IP since 11.12.2026: 403)."""
    own = client is None
    http = client or httpx.Client(
        headers={"user-agent": cfg.user_agent}, timeout=cfg.timeout_seconds, follow_redirects=True, proxy=proxy
    )
    try:
        response = http.get(cfg.seret_list_url)
        response.raise_for_status()
        cards = parse_list(decode(response.content))
        if not cards:
            log.warning("films: Seret's new-films list has no film (markup changed?)")
        films = []
        for card in cards:
            if card.mid in known:
                films.append(Film(card.mid, card.title, card.english, dated(card, today, None)))
                continue
            premiere, genres, english = None, list(card.genres), card.english
            if not (stop and stop.is_set()):
                time.sleep(cfg.seret_delay_seconds)
                try:
                    page = http.get(cfg.seret_movie_url.format(mid=card.mid))
                    page.raise_for_status()
                    premiere, page_genres, page_english = parse_movie(decode(page.content))
                    genres = page_genres or genres
                    english = page_english or english
                except httpx.HTTPError as exc:
                    log.info("films: Seret page of %s (MID %d) failed: %s", card.title, card.mid, exc)
            films.append(Film(card.mid, card.title, english, dated(card, today, premiere), genres))
    finally:
        if own:
            http.close()
    return films


__all__ = ["Film", "Listed", "dated", "fetch", "parse_list", "parse_movie", "release_week"]
