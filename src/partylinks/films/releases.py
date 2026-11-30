"""Each film's release date in Israel, its kids' flag and its card's titles, from all its listings and Seret.

The date, in this order:
1. the chains' own, on their listings (``extra[RELEASED]``: Cinema City's ``dateStarted``, Planet / Rav-Hen's
   ``releaseDate``): the earliest, so a film is never newer than any chain says;
2. Seret's (films.seret), for a film no chain dates: Lev's, HOT's, Movieland's and the cinematheques' films;
3. the date the title's row had (a chain that stopped listing the film, Seret's list past week 4).
A film none of them ever dated has none and is in no new-films row: a first-seen date would call every classic a
cinematheque or a chain's nostalgia club brings back ("סינמה נוסטלגיה - נשק קטלני" at HOT) new.

Cinema City's features with no category are its live shows (רעותי, מותק Forever, היי סקול דרמה: 30.11.2026), not
films: their dates are not taken (the cinemacity scraper leaves them undated too).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Hashable, Iterable, Mapping, Sequence
from datetime import date

from partylinks.films import kids as kids_of
from partylinks.films import titles
from partylinks.films.seret import Film
from partylinks.films.store import Listing, Resolved

_SERET = "seret"


def resolve(
    found: Sequence[Listing], seret: Sequence[Film], before: Mapping[str, tuple[date | None, str | None]] | None = None
) -> list[Resolved]:
    """Every listing title's film, release date (and its source), kids' flag and whether it may name the card.

    ``before``: each title's stored (release date, source), kept when nothing dates its film now."""
    before = before or {}
    items: list[tuple[Hashable, str, Iterable[str | None]]] = [
        (("l", x.key), x.title, sorted(x.english)) for x in found
    ]
    items += [(("s", f.mid), f.title, [f.english]) for f in seret]
    film_of = titles.group(items)
    members: dict[str, list[Listing]] = defaultdict(list)
    for x in found:
        members[film_of[("l", x.key)]].append(x)
    seret_of: dict[str, list[Film]] = defaultdict(list)
    for f in seret:
        seret_of[film_of[("s", f.mid)]].append(f)
    out: list[Resolved] = []
    for film, listed in members.items():
        # A live show in a hall (Cinema City's live_show) is no film: undated and never a card, whatever date an
        # earlier run or Seret gave its title (רעותי, היי סקול דרמה were dated on 30.11.2026).
        live = any(x.live for x in listed)
        released, dated_by = (None, None) if live else _released(listed, seret_of.get(film, []), before)
        signs = [kids_of.signals(x.title, sorted(x.genres), sorted(x.languages)) for x in listed]
        signs += [kids_of.signals("", f.genres) for f in seret_of.get(film, [])]
        ages = [x.max_age for x in listed if x.max_age is not None]
        is_kids = kids_of.is_kids(signs, max(ages) if ages else None)
        # The card's name: a plain Hebrew title, else any Hebrew one that is no foreign dub, else any Hebrew one.
        names = [x for x in listed if titles.is_hebrew(x.title)]
        plain = [x for x in names if titles.plain_name(x.title)] or [
            x for x in names if not titles.foreign_dub(x.title)
        ]
        shown = set() if live else {x.key for x in (plain or names)}
        out += [
            Resolved(x.key, film, released, dated_by, is_kids, x.key in shown, x.title, sorted(x.sources))
            for x in listed
        ]
    return out


def _released(
    listed: Sequence[Listing], seret: Sequence[Film], before: Mapping[str, tuple[date | None, str | None]]
) -> tuple[date | None, str | None]:
    chains = [(d, source) for x in listed for source, d in x.released.items()]
    if chains:
        return min(chains)
    if seret:
        return min(f.released for f in seret), _SERET
    stored = [before[x.key] for x in listed if x.key in before and before[x.key][0] is not None]
    if stored:
        return min(stored, key=lambda s: s[0] or date.max)
    return None, None


__all__ = ["resolve"]
