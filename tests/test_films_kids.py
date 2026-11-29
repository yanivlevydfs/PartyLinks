"""partylinks.films.kids: kids' and family films by each chain's own fields (30.11.2026)."""

from __future__ import annotations

from partylinks.films.kids import hebrew_dub, is_kids, signals


def test_signals_per_chain() -> None:
    # Cinema City: its categories, one comma-separated string
    assert signals("סודות פארק הדינוזאורים-מדובב", ["ילדים,הרפתקה,KIDSHOW"]) == (True, False)
    assert signals("שרק-חגיגות 25 שנה!-מדובב", ["קומדיה,אנימציה,הרפתקה,KIDSHOW"]) == (True, True)
    assert signals("יער פרא", ["אנימציה"]) == (False, True)
    assert signals("פגוש את הכלה-מדובב לרוסית", ["קומדיה"]) == (False, False)  # a Russian dub says nothing
    # Planet / Rav-Hen: attributes and the screening's language
    assert signals("שרק - חגיגות 25 שנה!", ["animation", "comedy", "family", "other"]) == (True, True)
    assert signals("מרגלים מהאגדות", ["animation"], ["dubbed", "dubbed-lang-he"]) == (True, True)
    assert signals("וולפגנג", ["drama", "foreign"]) == (False, False)
    # Movieland: its genres
    assert signals("פיניק להציל את המפלצות (מדובב)", ["ילדים", "אנימציה", "לכל המשפחה"]) == (True, True)
    # HOT: the title only
    assert signals("סודות פארק הדינוזאורים מדובב לעברית") == (True, False)
    assert signals("דרדסים מדובב לערבית") == (False, False)
    assert signals("איך לשדוד בנק") == (False, False)


def test_hebrew_dub() -> None:
    assert hebrew_dub("אנגרי בירדס 3-מדובב") and hebrew_dub("פיניק (מדובב)") and hebrew_dub("וונדר-דוג מדובב לעברית")
    assert not hebrew_dub('הנוקמים: עלייתו של ד"ר דום- מדובב לצרפתי') and not hebrew_dub("אנגרי בירדס 3-אנגלית")


def test_is_kids() -> None:
    assert is_kids([(False, False), (True, False)], max_age=None)  # one chain's kids' category is enough
    assert is_kids([(False, True)], max_age=12)  # an animation rated 12+ (יער פרא at Cinema City)
    assert not is_kids([(False, True)], max_age=14)  # adult animation
    assert not is_kids([(False, False)], max_age=None)  # "allowed for all ages" alone is no sign
    assert not is_kids([], max_age=None)
