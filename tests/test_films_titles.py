"""partylinks.films.titles: one film across the chains, with the titles each chain listed on 30.11.2026."""

from __future__ import annotations

from partylinks.films.titles import english_key, foreign_dub, group, is_hebrew, key, plain_name


def test_key_drops_versions_dubs_and_second_titles() -> None:
    # Cinema City
    assert key("פגוש את הכלה-מדובב לרוסית") == key("פגוש את הכלה-מדובב לצרפתית") == "פגוש את הכלה"
    assert key("סודות פארק הדינוזאורים-מדובב") == "סודות פארק הדינוזאורים"
    assert key("שרק-חגיגות 25 שנה!-מדובב") == "שרק חגיגות 25 שנה"
    assert key('הנוקמים: עלייתו של ד"ר דום- מדובב לצרפתי') == key('הנוקמים: עלייתו של ד"ר דום')
    assert key("גאטו-אנגלית") == "גאטו"
    # HOT
    assert key("איך לשדוד בנק מדובב לרוסית КАК ОГРАБИТЬ БАНК") == "איך לשדוד בנק"
    assert key("לאן لوين") == "לאן"
    assert key("גורל-נאסיב") == key("גורל- נאסיב") == "גורל נאסיב"
    assert key("סופר מריו גלקסי הסרט מדובב לערבית - سوبر ماريو جالاكسي") == "סופר מריו גלקסי הסרט"
    assert key("סולטיז הסרט - וולוג ה-100 הקרנה רגישה") == key("סולטיז הסרט - וולוג ה-100")
    assert key("שרק אנגלית - חגיגות 25 שנה") == "שרק חגיגות 25 שנה"
    assert key("מיניונים ומפלצות מדובב לעברית") == "מיניונים ומפלצות"
    # Planet, Movieland, Lev, the cinematheques, Seret
    assert key("שרק - חגיגות 25 שנה!") == "שרק חגיגות 25 שנה"
    assert key("פיניק להציל את המפלצות (מדובב)") == key("פיניק: להציל את המפלצות-מדובב")
    assert key("משחקי הרעב: זריחה על האסיף") == "משחקי הרעב זריחה על האסיף"
    assert key('לראות את הכל  (ה"ק)') == key("לראות את הכל")
    assert key("סקרוג'") == key("סקרוג׳") == "סקרוג"
    assert key("ЗНАКОМСТВО С ФАКЕРАМИ: НОВАЯ ГЛАВА - Foc") == "foc"


def test_key_keeps_the_film() -> None:
    assert key("בחורים טובים 3") != key("בחורים טובים")
    assert key("עצום!") == "עצום"
    assert key("הכוורן 2") == "הכוורן 2"


def test_english_hebrew_and_dub() -> None:
    assert english_key("Focker In-Law") == english_key("Focker In Law") == "focker in law"
    assert english_key("The Hunger Games Sunri...") is None  # Seret's list cuts long titles
    assert english_key("ab") is None
    assert is_hebrew("לאן لوين") and not is_hebrew("СКРУДЖ - Ebenezer")
    assert foreign_dub("פגוש את הכלה-מדובב לרוסית") and foreign_dub("הנוקמים- מדובב לצרפתי")
    assert not foreign_dub("סודות פארק הדינוזאורים-מדובב")
    assert not foreign_dub("וונדר-דוג מדובב לעברית") and not foreign_dub("לאן")


def test_group_across_chains() -> None:
    film = group([
        ("cc", "שרק-חגיגות 25 שנה!-מדובב", ["Shrek (25 years)"]),
        ("hot-en", "שרק אנגלית - חגיגות 25 שנה", []),
        ("hot-sensory", "שרק עברית -25 שנה - הקרנה רגישה", []),  # a sensory screening, words dropped
        ("planet", "שרק - חגיגות 25 שנה!", []),
        ("seret", "שרק - חגיגות 25 שנה", ["Shrek"]),
        ("cc-scrooge", "סקרוג'", ["Ebenezer"]),
        ("planet-ru", "СКРУДЖ - Ebenezer", []),  # Planet's Russian copy: by its English title
        ("cc-bride", "פגוש את הכלה", ["Focker In-Law"]),
        ("seret-bride", "פגוש את הכלה", ["Focker In Law"]),
        ("cc-bride-fr", "פגוש את הכלה-מדובב לצרפתית", ["Mon beau-père, ma belle-fille et moi"]),
        ("hot-boys3", "בחורים טובים 3", []),
        ("boys", "בחורים טובים", []),  # another film: the sequel's number tells them apart
        ("odd", "!!!", []),
    ])  # fmt: skip
    assert {film[i] for i in ("cc", "hot-en", "hot-sensory", "planet", "seret")} == {"שרק 25 שנה"}
    assert film["cc-scrooge"] == film["planet-ru"] == "סקרוג"  # the Hebrew key names the film
    assert film["cc-bride"] == film["seret-bride"] == film["cc-bride-fr"] == "פגוש את הכלה"
    assert film["hot-boys3"] != film["boys"]
    assert film["odd"] == "odd"


def test_plain_name() -> None:
    assert plain_name("לאן") and plain_name("סודות פארק הדינוזאורים-מדובב") and plain_name("שרק - חגיגות 25 שנה!")
    assert not plain_name("לאן لوين") and not plain_name('לראות את הכל  (ה"ק)')
    assert not plain_name("פגוש את הכלה-מדובב לרוסית") and not plain_name("СКРУДЖ - Ebenezer")


def test_a_preview_screening_is_the_film() -> None:
    """Movieland's "לראות את הכל טרום בכורה" showed its tag on the card (30.11.2026)."""
    assert key("לראות את הכל טרום בכורה") == key("לראות את הכל") == key("לראות את הכל - הקרנת בכורה")
    assert not plain_name("לראות את הכל טרום בכורה") and plain_name("לראות את הכל")
