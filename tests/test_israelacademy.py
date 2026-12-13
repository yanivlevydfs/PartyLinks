"""The Israel Academy of Sciences and Humanities (academy.ac.il): the events board and an event page, real responses
(13.12.2026; the analytics id and the ASP.NET view state blanked)."""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

import pytest

from partylinks.config import Settings
from partylinks.enrichment import Enricher
from partylinks.parsing import ParseError, zone
from partylinks.scrapers.israelacademy import IsraelAcademySettings, parse_entry, parse_listing

FIXTURES = Path(__file__).parent / "fixtures" / "israelacademy"
TZ = "Asia/Jerusalem"
IL = zone(TZ)
CONFIG = Settings()
SETTINGS = IsraelAcademySettings.model_validate(CONFIG.sources["israelacademy"])
ENTRY = "https://www.academy.ac.il/Index/Entry.aspx?nodeId=741&entryId=22931"


def _page() -> str:
    return (FIXTURES / "entry_22931.html").read_text(encoding="utf-8")


def test_board_lists_the_coming_events_only() -> None:
    listing = parse_listing((FIXTURES / "events.html").read_text(encoding="utf-8"), SETTINGS)
    assert [entry for entry, _, _ in listing] == ["22925", "22927", "22931", "22929"]
    _, url, image = listing[2]
    assert url == ENTRY
    assert image is not None and image.startswith("https://www.academy.ac.il/Index/BinaryWrite.axd?fileId=")


def test_study_evening_page() -> None:
    event = parse_entry("22931", ENTRY, None, _page(), SETTINGS, IL)
    assert event is not None
    assert event.title == "ערב עיון לכבוד חבר האקדמיה פרופ' משה אידל בהגיעו לגבורות"
    assert event.start_at == datetime(2027, 1, 11, 16, 0, tzinfo=IL)
    assert event.end_at == datetime(2027, 1, 11, 20, 0, tzinfo=IL)
    assert event.venue_name == "האקדמיה הלאומית הישראלית למדעים" and event.city == "ירושלים"
    assert (event.latitude, event.longitude) == (31.7704165, 35.2156606)
    assert event.extra["purchase_url"] == "https://idel2026.forms-wizard.online/users/new"
    assert event.source_genres == ["ערב עיון"]
    assert event.tickets == []  # the site states no price: never a 0 / free by default
    assert event.description is not None and "דבר בעל היובל" in event.description
    assert "הקודם" not in event.description
    enriched = Enricher(CONFIG.enrichment, TZ).enrich(event)
    assert enriched is not None and enriched.genres


def test_live_stream_only_is_left_out() -> None:
    page = re.sub(r'(<var class="atc_location">)[^<]*', r"\1בשידור חי בעמוד זה", _page())
    assert 'atc_location">בשידור חי' in page
    assert parse_entry("22931", ENTRY, None, page, SETTINGS, IL) is None


def test_page_without_start_fails() -> None:
    page = _page().replace("01/11/2027 16:00", "")
    with pytest.raises(ParseError):
        parse_entry("22931", ENTRY, None, page, SETTINGS, IL)
