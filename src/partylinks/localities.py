"""The Israeli town an English (or Hebrew) free text names: "Bnei Brak (meeting point provided upon registration)".

``localities.json`` holds every locality of the Central Bureau of Statistics' list (data.gov.il, resource
5c78e9fa-c2e2-4771-93ff-7f400a12f7ba, read 16.12.2026; Bedouin tribes left out): its Hebrew and its official Latin
name. The official Latin spelling is rarely the one sites write ("BENE BERAQ", "PETAH TIQWA"), so GeoNames' spellings
are known too, and after them a name matches by its sound: its consonants, with the letters that stand for one Hebrew
letter made one (q / k, w / v, tz / z, ch / kh / h) and vowels and double letters dropped.

Many small localities are also ordinary words or first names (Nov, Dan, Alma): a one-word name counts only for a town
of 2,000+ people, or where it is a whole part of the text ("Moshav Nov, Golan"). A street ("Haifa Street 5") is no town.
"""

from __future__ import annotations

import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

from partylinks import geonames

_HEBREW = re.compile(r"[א-ת]")
_NIQQUD = re.compile(r"[֑-ׇ]")
_PARTS = re.compile(r"[,;:()\[\]/|\n]|\s[-–—]\s")  # what separates a town from the rest of an address
_APOSTROPHES = re.compile(r"['’‘`´׳ʼ\"״]")
_KIND = re.compile(r"^(?:kibbutz|kibutz|moshav|moshava|village of|city of|קיבוץ|מושב)\s+")
_STREET = {"street", "st", "road", "rd", "blvd", "boulevard", "ave", "avenue", "way", "lane"}
_MAX_WORDS = 5
_BIG = 2000  # people: a one-word name of a smaller place is often a word
_MIN_SOUND = 4  # consonants of a name matched by its sound
# Everyday names neither list has, or that two localities share in Latin letters (Ein Hod, the artists' village).
_EVERYDAY = {
    "jaffa": "תל אביב", "yafo": "תל אביב", "old jaffa": "תל אביב", "tzfat": "צפת", "tsfat": "צפת",
    "maalot": "מעלות-תרשיחא", "kadima": "קדימה-צורן", "tzoran": "קדימה-צורן", "yokneam": "יקנעם עילית",
    "ein hod": "עין הוד", "abu gosh": "אבו גוש", "abu ghosh": "אבו גוש",
}  # fmt: skip


def _words(text: str) -> list[str]:
    text = unicodedata.normalize("NFKD", _NIQQUD.sub("", text.lower()))
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.findall(r"[a-zא-ת0-9]+", _APOSTROPHES.sub("", text))


def _sound(phrase: str) -> str:
    """The consonants of a Latin name: "bnei brak" and "bene beraq" are both "bn brk"."""
    out = []
    for word in phrase.split():
        for old, new in (("tz", "z"), ("ts", "z"), ("kh", "h"), ("ch", "h"), ("ph", "f"), ("q", "k"), ("w", "v")):
            word = word.replace(old, new)
        word = word[0] + re.sub(r"[aeiouy]|(?<=[a-z])h$", "", word[1:])
        out.append(re.sub(r"(.)\1+", r"\1", word))
    return " ".join(out)


@lru_cache(maxsize=1)
def _index() -> tuple[dict[str, str], dict[str, str], frozenset[str]]:
    """(name -> Hebrew name, sound -> Hebrew name where one town has it, names of the bigger towns)."""
    rows: list[list[str]] = json.loads(Path(__file__).with_name("localities.json").read_text(encoding="utf-8"))
    names: dict[str, str] = dict(_EVERYDAY)
    for he, en in rows:
        for name in (he, en):
            if key := " ".join(_words(name)):
                names.setdefault(key, he)
    big: set[str] = set(_EVERYDAY)
    for town in sorted(geonames.israel(), key=lambda c: -c["population"]):
        spellings = [" ".join(_words(n)) for n in (town["name"], *town["alternatenames"])]
        # The official name of the same town, by any spelling the two lists share.
        known = next((names[s] for s in spellings if _HEBREW.search(s) and s in names), None)
        if known is None:
            continue
        for s in spellings:
            if len(s) > 2:
                names.setdefault(s, known)
                if town["population"] >= _BIG and names[s] == known:
                    big.add(s)
    sounds: dict[str, set[str]] = {}
    for name, he in names.items():
        if not _HEBREW.search(name):
            sounds.setdefault(_sound(name), set()).add(he)
    return names, {s: next(iter(h)) for s, h in sounds.items() if len(h) == 1}, frozenset(big)


def town_in(text: str | None) -> str | None:
    """The Hebrew name of the first Israeli locality ``text`` names, None when it names none."""
    parts = [_words(_KIND.sub("", p.strip().lower())) for p in _PARTS.split(text or "")]
    names, sounds, big = _index()
    for by_sound in (False, True):  # a spelling that is known, anywhere in the text, before one that only sounds so
        for words in parts:
            for i in range(len(words)):
                for n in range(min(_MAX_WORDS, len(words) - i), 0, -1):
                    phrase = " ".join(words[i : i + n])
                    after = words[i + n] if i + n < len(words) else ""
                    if after in _STREET or after.isdigit():
                        continue
                    whole = n == len(words)
                    if by_sound:
                        key = _sound(phrase)
                        if (n > 1 or whole) and len(key.replace(" ", "")) >= _MIN_SOUND and key in sounds:
                            return sounds[key]
                    elif phrase in names and (n > 1 or whole or phrase in big):
                        return names[phrase]
    return None
