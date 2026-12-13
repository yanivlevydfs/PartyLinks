"""4sport (4sport-live.com): the coming races tab and each race's registration form.

Fixtures (13.12.2026; the CSRF tokens and New Relic's key blanked, its inline loader dropped): the "אירועים
עתידיים" tab (10 races) and its empty page 2; the Tavor half marathon's form (4 heats, "מיקום האירוע"), the
Petah Tikva night run's (4 evening heats, a notes list), Ashkelon's (registration closed: its card sends people to
its own site) and the Jerusalem marathon's (asks the runner's country first: no heat table).
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

from partylinks.config import Settings
from partylinks.enrichment import Enricher
from partylinks.scrapers.foursport import FourSportSettings, Line, build_event, parse_form, parse_lines

TZ = "Asia/Jerusalem"
IL = ZoneInfo(TZ)
FIXTURES = Path(__file__).parent / "fixtures" / "foursport"


def _read(name: str) -> str:
    return (FIXTURES / name).read_text("utf-8")


def _settings() -> FourSportSettings:
    return FourSportSettings.model_validate(Settings().sources["foursport"])


def _line(ident: str) -> Line:
    return next(x for x in parse_lines(_read("upcoming.html")) if x.id == ident)


def test_upcoming_tab_lists_every_race_with_its_status_and_link() -> None:
    lines = parse_lines(_read("upcoming.html"))
    assert len(lines) == 10
    assert {x.status for x in lines} == {"registration"}
    tlv = next(x for x in lines if x.id == "4103")
    assert (tlv.title, tlv.day, tlv.redirect) == ("מרתון תל-אביב 2027", date(2027, 2, 26), True)
    assert tlv.website == "https://www.tlvmarathon.co.il/MenuDefault.aspx?id=9272"
    hermon = next(x for x in lines if x.id == "4034")
    assert (hermon.title, hermon.day, hermon.sport, hermon.redirect) == (
        "אתגר החרמון 2027",
        date(2027, 6, 4),
        "run",
        False,
    )
    assert parse_lines(_read("upcoming_empty.html")) == []  # the page after the last: the loop stops


def test_form_reads_heats_start_times_prices_and_place() -> None:
    form = parse_form(_read("form_tavor.html"))
    assert [(h.name, h.start.strftime("%H:%M") if h.start else None, h.price) for h in form.heats] == [
        ('5 ק"מ עממי', "07:30", Decimal("50.0")),
        ('5 ק"מ', "07:00", Decimal("95.0")),
        ('10 ק"מ', "06:50", Decimal("140.0")),
        ("חצי מרתון", "05:50", Decimal("170.0")),
    ]
    assert form.location == 'מתחם המועצה על יד ביה"ס כדורי'
    assert form.notes == ["רישום האירוע אינו כולל חולצה, ניתן לרכוש בנפרד"]
    assert not form.closed


def test_race_starts_at_its_first_heat_in_its_measured_place() -> None:
    s = _settings()
    event = build_event(_line("4056"), parse_form(_read("form_tavor.html")), s, TZ)
    assert (event.source, event.source_event_id, event.title) == ("foursport", "4056", "חצי מרתון התבור 2027")
    assert event.start_at == datetime(2027, 3, 26, 5, 50, tzinfo=IL) and event.time_known  # the half marathon
    assert event.end_at is None  # no end on the site: the end rule applies
    assert (event.venue_name, event.city) == ('מתחם המועצה ליד בי"ס כדורי', "כדורי")
    assert (event.latitude, event.longitude) == (32.7028194, 35.4077864)
    assert (event.min_price, event.max_price) == (Decimal("50.0"), Decimal("170.0"))
    assert str(event.url) == "https://www.4sport-live.com/registration/preHome2?event=4056&lan=H"
    assert event.extra["purchase_url"] == str(event.url)
    assert event.images == ["https://public.4sport-live.com/events/4056/graphics/Event.png"]
    assert "חצי מרתון · זינוק 05:50 · ₪170" in (event.description or "")
    enriched = Enricher(Settings().enrichment, TZ).enrich(event)
    assert enriched is not None and "running" in enriched.genres


def test_night_run_has_evening_heats_notes_and_no_pin() -> None:
    event = build_event(_line("4028"), parse_form(_read("form_pt.html")), _settings(), TZ)
    assert event.start_at == datetime(2027, 6, 3, 19, 30, tzinfo=IL)  # the 600 m kids' heat
    assert event.city == "פתח תקווה" and event.latitude is None  # no start place published: no guessed pin
    assert "תושבי פתח תקווה זכאים ל-10%" in (event.description or "")


def test_redirect_race_links_its_own_site_and_is_dated_only() -> None:
    line = _line("4037")
    assert line.redirect
    event = build_event(line, None, _settings(), TZ)
    assert str(event.url) == "https://ashkelon.runisrael.org.il/" == event.extra["purchase_url"]
    assert event.start_at == datetime(2027, 4, 9, tzinfo=IL) and not event.time_known
    assert (event.venue_name, event.city) == ("חוף אשקלונה", "אשקלון") and event.latitude is not None
    assert event.tickets == [] and event.min_price is None


def test_closed_and_country_first_forms_give_no_tiers() -> None:
    closed = parse_form(_read("form_closed.html"))
    assert closed.closed and closed.heats == []
    country = parse_form(_read("form_country.html"))
    assert country.heats == [] and not country.closed
    event = build_event(_line("4002"), country, _settings(), TZ)
    assert not event.time_known and event.min_price is None
    assert (event.venue_name, event.city) == ("גן סאקר", "ירושלים")


def test_a_bare_zero_heat_is_no_price() -> None:
    page = _read("form_tavor.html").replace("140.0", "0.0", 1)
    form = parse_form(page)
    assert next(h for h in form.heats if h.name == '10 ק"מ').price is None  # never free on a bare 0
    event = build_event(_line("4056"), form, _settings(), TZ)
    assert not any(t.price == 0 for t in event.tickets)
