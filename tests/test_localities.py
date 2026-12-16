"""The town a free text names, among all Israeli localities (``partylinks.localities``)."""

from __future__ import annotations

import pytest

from partylinks.config import get_settings
from partylinks.enrichment import Enricher
from partylinks.localities import _index, town_in


@pytest.mark.parametrize(
    ("text", "town"),
    [
        ("Bnei Brak (meeting point provided upon registration)", "בני ברק"),
        ("Petach Tikva", "פתח תקווה"),
        ("12 Herzl St, Kiryat Ono", "קרית אונו"),
        ("Kiryat Tivon", "קרית טבעון"),
        ("Ness Ziona", "נס ציונה"),
        ("Old City, Jerusalem", "ירושלים"),
        ("Tel Aviv-Yafo", "תל אביב"),
        ("Jaffa", "תל אביב"),
        ("Modi'in", "מודיעין"),
        ("Tzfat", "צפת"),
        ("Acre", "עכו"),
        ("Ein Hod artists' village", "עין הוד"),
        ("Yokneam", "יקנעם עילית"),
        ("Zichron Ya’akov", "זכרון יעקב"),
        ("Moshav Nov, Golan", "נוב"),
        ("Kibbutz Ein Gedi", "עין גדי"),
        ("סיור בבני ברק", None),  # a Hebrew prefix letter: the enrichment's own reading
        ("בני ברק", "בני ברק"),
    ],
)
def test_the_town_and_its_canonical_name(text: str, town: str | None) -> None:
    settings = get_settings()
    found = town_in(text)
    assert (Enricher(settings.enrichment, settings.timezone).canonical_city(found, None) if found else None) == town


@pytest.mark.parametrize(
    "text",
    [None, "", "Private home of Dan", "Meeting in the park, 5 Haifa Street", "To be provided", "Somewhere Unknown",
     "Meeting point provided upon registration", "Central bus station car park", "The National Library",
     "Community Center", "Botanical Gardens", "English book shop", "Golan Heights"],
)  # fmt: skip
def test_no_town(text: str | None) -> None:
    assert town_in(text) is None


def test_every_official_name_is_known() -> None:
    names, _, _ = _index()
    assert len(set(names.values())) > 1290
