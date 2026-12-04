"""Descriptions are tidied whatever the source sent; times abroad are the venue's; a date alone has no time."""

from datetime import UTC, datetime

from partylinks.config import get_settings
from partylinks.enrichment import Enricher
from partylinks.models import ScrapedEvent
from partylinks.parsing import has_time, read_clock, tidy_text
from partylinks.places import city_abroad, city_name, city_zone


def test_spaces_lines_and_marks() -> None:
    raw = "  מסיבה\xa0\xa0גדולה\t בתל אביב  \r\n\r\n\r\n\u200f  שורה\u2009שנייה \n\n\n\n"
    assert tidy_text(raw) == "מסיבה גדולה בתל אביב\n\nשורה שנייה"


def test_markup_and_entities_left_as_text() -> None:
    assert tidy_text("שורה<br>שנייה<br/><p>פסקה</p>") == "שורה\nשנייה\nפסקה"
    assert tidy_text("Tom &amp; Jerry&nbsp;&quot;live&quot;") == 'Tom & Jerry "live"'
    assert tidy_text("a < b and c > d") == "a < b and c > d"  # no tag: left alone
    assert tidy_text("cafÃ© &lt;b&gt;live&lt;/b&gt;") == "café live"  # broken encoding, escaped markup


def test_punctuation_and_repeats() -> None:
    assert tidy_text("שלום , עולם . ( מוזמנים ) :)") == "שלום, עולם. (מוזמנים) :)"
    assert tidy_text("כרטיסים בקופה\nכרטיסים בקופה\nסוף") == "כרטיסים בקופה\nסוף"
    assert tidy_text("כותרת\n\nכותרת") == "כותרת\n\nכותרת"  # a blank line apart: on purpose
    assert tidy_text(" \n\u200b \n") is None


def test_description_tidied_on_the_model() -> None:
    event = ScrapedEvent(source="x", source_event_id="1", url="https://a.b", title="t", description="  a  \n\n\n\n b ")
    assert event.description == "a\n\nb"


def test_city_with_extras() -> None:
    london, paris = city_abroad("לונדון, אנגליה", "GB"), city_abroad("Saint-Denis (Paris)", "FR")
    assert london is not None and london[1][0] == "London"
    assert paris is not None and paris[1][0] == "Paris"
    assert city_zone("ניו יורק", "US") == "America/New_York"
    assert city_zone("Los Angeles", "US") == "America/Los_Angeles"
    assert city_name("ברלין, גרמניה", "DE") == "ברלין"
    assert city_name("BERLIN, GERNANY", "DE") == "Berlin"
    assert city_name("מינכן, גרמניה", "DE") == "מינכן"
    assert city_name("Saint-Denis (Paris)", "FR") == "Paris"
    assert city_name("פריז", "FR") == "פריז" and city_name("Halle (Saale)", "DE") == "Halle (Saale)"
    assert city_name("וגטור, גואה", "IN") == "וגטור, גואה"  # unknown place: kept as given


def test_venue_time_and_date_alone() -> None:
    settings = get_settings()
    enricher = Enricher(settings.enrichment, settings.timezone)
    base = {"source": "x", "url": "https://a.b", "title": "t", "country": "DE", "city": "ברלין"}
    party = enricher.enrich(ScrapedEvent(**base, source_event_id="1", start_at=datetime(2026, 11, 6, 22, tzinfo=UTC)))
    assert party is not None
    assert party.time_zone == "Europe/Berlin"
    assert party.local_date is not None
    assert party.local_date.isoformat() == "2026-11-06"  # 23:00 in Berlin, already the 7th in Israel
    assert party.time_slot is not None
    day = datetime.fromisoformat("2026-11-06T00:00:00+02:00")  # a date alone, read as Israel's midnight
    show = enricher.enrich(ScrapedEvent(**base, source_event_id="2", start_at=day, time_known=False))
    assert show is not None
    assert show.local_date is not None
    assert show.local_date.isoformat() == "2026-11-06" and show.time_slot is None
    assert not has_time("2026-11-06") and has_time("2026-11-06T20:00:00")
    hour = enricher.enrich(ScrapedEvent(**base, source_event_id="3", start_at=day.replace(hour=21), time_known=False))
    assert hour is not None
    assert hour.time_known  # an hour is there: never turned into an all-day event


def test_read_clock() -> None:
    assert [str(read_clock(v)) for v in ("21:00", "20:30 ", "8:50 PM", "12:15 am", "בשעה 19:30", "0:30")] == [
        "21:00:00", "20:30:00", "20:50:00", "00:15:00", "19:30:00", "00:30:00",
    ]  # fmt: skip
    assert read_clock("") is None and read_clock("TBA") is None and read_clock("2026-11-06") is None


def test_a_title_reads_its_html_entities() -> None:
    """4.12.2026: "Olim Herzliya - Parent &amp; Child" on a card; some sources escape twice."""
    from partylinks.models import ScrapedEvent

    title = "Parent &amp; Child &amp;amp; &#39;Kids&#39; AT&T R&B"
    event = ScrapedEvent(source="t", source_event_id="1", url="https://example.com", title=title)  # pyright: ignore[reportArgumentType]
    assert event.title == "Parent & Child & 'Kids' AT&T R&B"


def test_a_title_with_no_letter_gets_a_name() -> None:
    """GO-OUT's Justhat night (4.12.2026) had no title and led the "טכנו" search as an empty card; Dice,
    Eventbrite and Posh had "@", '"', "!". The lineup, the organizer (once) or the description's first line."""
    base = {
        "source": "goout",
        "source_event_id": "1",
        "url": "https://x.example/1",
        "start_at": datetime(2026, 12, 4, 20, tzinfo=UTC),
    }
    assert (
        ScrapedEvent(**base, title="", organizer="Justhat Justhat", description="Justhat.Just us.").title == "Justhat"
    )
    assert ScrapedEvent(**base, title="@", artists=["DJ A", "DJ B"], organizer="Org").title == "DJ A · DJ B"
    assert ScrapedEvent(**base, title="!", description="\n🖤\nמסיבת סוף שנה\nעוד").title == "מסיבת סוף שנה"
    assert ScrapedEvent(**base, title="KROM | קרום", organizer="Org").title == "KROM | קרום"  # a name: kept
    assert ScrapedEvent(**base, title="").title == ""  # nothing to name it by
