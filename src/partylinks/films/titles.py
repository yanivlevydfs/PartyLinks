"""One film across the chains: a listing's title -> its film's key, and listings grouped into films.

Each chain names the same film its own way (30.11.2026):
Cinema City "שרק-חגיגות 25 שנה!-מדובב", "פגוש את הכלה-מדובב לרוסית", "גורל- נאסיב";
HOT "שרק אנגלית - חגיגות 25 שנה", "איך לשדוד בנק מדובב לרוסית КАК ОГРАБИТЬ БАНК", "לאן لوين", "גורל-נאסיב";
Planet "שרק - חגיגות 25 שנה!", "ЗНАКОМСТВО С ФАКЕРАМИ: НОВАЯ ГЛАВА - Foc";
the Jerusalem Cinematheque "לראות את הכל  (ה\"ק)"; Seret "שרק - חגיגות 25 שנה", "משחקי הרעב: זריחה על האסיף".

``key`` drops what tells the versions apart (the dub and its language, the screening's language, 3D / IMAX,
a sensory screening, the cinematheque's "(ה"ק)"), second titles in Arabic or Cyrillic, and punctuation. Two
titles are then one film when their keys or English titles are equal, or when one's words (three or more) are all
in the other and what the other adds is no number ("שרק 25 שנה" in "שרק חגיגות 25 שנה"; "בחורים טובים" is not
"בחורים טובים 3").
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Hashable, Iterable, Sequence

_HEBREW = re.compile(r"[א-ת]")
# A second title in another script: Arabic ("لوين"), Cyrillic ("КАК ОГРАБИТЬ БАНК").
_OTHER_SCRIPT = re.compile(r"[Ѐ-ԯ؀-ۿݐ-ݿࢠ-ࣿ]+")
# The dub and its language: "מדובב", "-מדובב לרוסית", "(מדובב)", "מדובב לצרפתי".
DUB = re.compile(r"מדובב(?:ת|ים)?(?:\s*ל(?P<lang>[א-ת]+))?")
_REGULAR = re.compile(r"\(?\s*(?<!\w)ה\"ק(?!\w)\s*\)?")  # the cinematheque's regular screening, "(ה"ק)"
_TAGS = re.compile(
    r"(?<!\w)(?:אנגלית|עברית|בעברית|באנגלית|תלת[\s-]?מימד|2d|3d|4dx|imax|vip|atmos|screenx"
    r"|הקרנה רגישה|הקרנות רגישות|גרסה מקורית|טרום[\s-]?בכורה|הקרנת בכורה)(?!\w)"
)
_PREVIEW = re.compile(r"(?<!\w)(?:טרום[\s-]?בכורה|הקרנת בכורה)(?!\w)")
_PUNCT = re.compile(r"[^\w\s]|_")
_SPACE = re.compile(r"\s+")
_DIGITS = re.compile(r"^\d+$")


def _clean(title: str) -> str:
    text = unicodedata.normalize("NFKC", title).lower()
    return text.replace("״", '"').replace("׳", "'").replace("’", "'").replace("–", "-").replace("—", "-")


def key(title: str) -> str:
    """The film's key: "שרק אנגלית - חגיגות 25 שנה" -> "שרק חגיגות 25 שנה"; "" when nothing is left."""
    text = _REGULAR.sub(" ", _clean(title))
    text = DUB.sub(" ", text)
    text = _OTHER_SCRIPT.sub(" ", text)
    text = _PUNCT.sub(" ", text)
    text = _TAGS.sub(" ", text)
    return _SPACE.sub(" ", text).strip()


def english_key(title: str | None) -> str | None:
    """An English title's key ("Focker In-Law" -> "focker in law"); None for none or a cut one ("The Hunger...")."""
    if not title or title.rstrip().endswith(("...", "…")):
        return None
    text = _SPACE.sub(" ", _PUNCT.sub(" ", _clean(title))).strip()
    return text if len(text) >= 4 and not _HEBREW.search(text) else None


def is_hebrew(title: str) -> bool:
    """A title in Hebrew letters (a card's name must be): Planet's Russian copies are not."""
    return bool(_HEBREW.search(title))


def foreign_dub(title: str) -> bool:
    """Dubbed into another language than Hebrew ("-מדובב לרוסית"): a version, not the card's choice."""
    return any((m.group("lang") or "עברית") not in ("עברית", "עברי") for m in DUB.finditer(_clean(title)))


def plain_name(title: str) -> bool:
    """A Hebrew title that names the film alone: no foreign dub, second title in Arabic / Cyrillic or the
    cinematheque's "(ה"ק)" ("לאן" rather than HOT's "לאן لوين")."""
    text = _clean(title)
    return (
        is_hebrew(title)
        and not foreign_dub(title)
        and not _OTHER_SCRIPT.search(text)
        and not _REGULAR.search(text)
        and not _PREVIEW.search(text)  # Movieland's "לראות את הכל טרום בכורה" (30.11.2026)
    )


def _contains(small: str, big: str) -> bool:
    """``small``'s words (three or more) are all in ``big``, which adds no number."""
    few, many = small.split(), big.split()
    if len(few) < 3 or len(few) >= len(many) or not set(few) <= set(many):
        return False
    return not any(_DIGITS.match(w) for w in set(many) - set(few))


class _Groups:
    def __init__(self) -> None:
        self.parent: dict[Hashable, Hashable] = {}

    def find(self, x: Hashable) -> Hashable:
        self.parent.setdefault(x, x)
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def join(self, a: Hashable, b: Hashable) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[max(ra, rb, key=str)] = min(ra, rb, key=str)


def group(items: Sequence[tuple[Hashable, str, Iterable[str | None]]]) -> dict[Hashable, str]:
    """(id, title, English titles) -> each id's film: its group's smallest Hebrew key (stable across passes).

    Ids whose title leaves no key (all punctuation) stay films of their own, under their id."""
    groups = _Groups()
    keys = {item_id: key(title) for item_id, title, _ in items}
    by_key: dict[str, Hashable] = {}
    by_english: dict[str, Hashable] = {}
    for item_id, _, english in items:
        groups.find(item_id)
        if k := keys[item_id]:
            groups.join(item_id, by_key.setdefault(k, item_id))
        # A title left with Latin letters only is an English one: Planet's "СКРУДЖ - Ebenezer" is Cinema City's
        # סקרוג' (English title "Ebenezer").
        for name in (*english, None if is_hebrew(k) else k):
            if e := english_key(name):
                groups.join(item_id, by_english.setdefault(e, item_id))
    distinct = sorted(by_key)
    for small in distinct:
        for big in distinct:
            if _contains(small, big):
                groups.join(by_key[small], by_key[big])
    members: dict[Hashable, list[Hashable]] = {}
    for item_id in keys:
        members.setdefault(groups.find(item_id), []).append(item_id)
    film: dict[Hashable, str] = {}
    for ids in members.values():
        named = sorted((keys[i] for i in ids if keys[i]), key=lambda k: (not is_hebrew(k), k))  # Hebrew first
        for i in ids:
            film[i] = named[0] if named else str(i)
    return film


__all__ = ["DUB", "english_key", "foreign_dub", "group", "is_hebrew", "key", "plain_name"]
