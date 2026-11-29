"""A kids' / family film, by what the chains and Seret say of it.

What each source gives (30.11.2026):
* Cinema City: the feature's categories, kept as ``extra.movie_genres`` ("ילדים,אנימציה,הרפתקה,KIDSHOW"), and
  the Hebrew dub in the title ("סודות פארק הדינוזאורים-מדובב");
* Planet / Rav-Hen: the film's attributes (``movie_genres`` "family", "animation") and the screening's
  language ``extra.languages`` "dubbed-lang-he";
* Movieland: ``movie_genres`` ("ילדים", "אנימציה", "לכל המשפחה");
* HOT: the title only ("פיניק להציל את המפלצות מדובב לעברית");
* Lev and the cinematheques: nothing (their kids' screenings are in Seret's genres or another chain's);
* Seret: the film's genres ("ילדים", "אנימציה", "משפחה").

A kids' category, a family one or a Hebrew dub says so (an adult film is not dubbed into Hebrew in Israel; a dub
into Russian or French is no sign: "פגוש את הכלה-מדובב לרוסית"). Animation alone says so unless a listing rates
it 14+ (adult animation). "Allowed for all ages" alone does not: most dramas are ("וולפגנג", "לאן").
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from partylinks.films.titles import DUB

KIDS_WORDS = frozenset({"ילדים", "kidshow", "משפחה", "לכל המשפחה", "משפחתי", "family", "kids", "children"})
ANIMATION_WORDS = frozenset({"אנימציה", "animation", "מצוירים"})
HEBREW_DUB_LANGUAGES = frozenset({"dubbed-lang-he"})
ADULT_AGE = 14  # an animation rated this or older is no kids' film


def _words(genres: Iterable[str | None]) -> set[str]:
    return {w.strip().lower() for g in genres if g for w in g.split(",") if w.strip()}


def hebrew_dub(title: str) -> bool:
    """ "-מדובב", "(מדובב)", "מדובב לעברית": dubbed into Hebrew."""
    return any((m.group("lang") or "עברית") in ("עברית", "עברי") for m in DUB.finditer(title))


def signals(title: str, genres: Sequence[str | None] = (), languages: Sequence[str] = ()) -> tuple[bool, bool]:
    """(a kids' sign, animation) of one listing: its title, its chain's genres and screening languages."""
    words = _words(genres)
    kids = bool(words & KIDS_WORDS) or hebrew_dub(title) or bool(set(languages) & HEBREW_DUB_LANGUAGES)
    return kids, bool(words & ANIMATION_WORDS)


def is_kids(listings: Iterable[tuple[bool, bool]], max_age: int | None) -> bool:
    """A film's listings' (kids, animation) signs and its highest age rating -> a kids' film."""
    seen = list(listings)
    if any(k for k, _ in seen):
        return True
    return any(a for _, a in seen) and (max_age is None or max_age < ADULT_AGE)


__all__ = ["hebrew_dub", "is_kids", "signals"]
