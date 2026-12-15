from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from partylinks.artistdb import ArtistBook
from partylinks.config import Settings, get_settings
from partylinks.db import Database
from partylinks.enrichment import Enricher
from partylinks.models import EntryType, ScrapedEvent, TicketTier

SETTINGS = Settings()  # loads config/settings.yaml
ENRICHER = Enricher(SETTINGS.enrichment, SETTINGS.timezone)

DESCRIPTION = """אחת המסיבות הכי חמות בעיר.

🎧 LINE UP

MAIN STAGE – MAINSTREAM & EDM:

DOR HADAD
MIA B2B MIKA
w/ SEAN ALONI

📅 חמישי | 22.10
⏰ 22:30

הפתעות כל הלילה עם DJ REYES על הבר.
"""


def make(**overrides: Any) -> ScrapedEvent:
    base: dict[str, Any] = {
        "source": "test",
        "source_event_id": "1",
        "url": "https://example.com/e/1",
        "title": "Techno Thursday",
        "description": DESCRIPTION,
        # 23:30 Thursday in Tel Aviv
        "start_at": datetime(2026, 10, 22, 20, 30, tzinfo=UTC),
        "address": "Rothschild Blvd 24, Tel Aviv-Yafo, Israel",
    }
    return ScrapedEvent(**(base | overrides))


def test_lineup_extracted_from_description() -> None:
    event = ENRICHER.enrich(make())
    assert event is not None
    assert event.lineup == ["DOR HADAD", "MIA", "MIKA", "SEAN ALONI", "DJ REYES"]


def test_promo_bullets_are_not_a_lineup() -> None:
    promo = "🎶 ליינאפ מטורף\n🌿 לוקיישן קסום\n🌀 סאונד ללא פשרות…\n\n🎧 הליינאפ\n\nברוח היום במה כולה ישראלית 🇮🇱\n"
    event = ENRICHER.enrich(make(description=promo))
    assert event is not None and event.lineup == []


def test_lineup_names_are_cleaned_and_split() -> None:
    text = (
        "LINE UP\nAZVELOS - Birthday Set\nrotemx {Q}\nLANDAU B2B ANSTY\nYAARA RONמיינסטרים עד הבוקר\n"
        "DRESS CODE: SHREK\n\nTBA LINE UP\n\nHIP HOP\nTATTOO ZONE\nALON VAINER\n\nKIPI\n\n"
        "ינגנו DJ Orel Amos ו-PLECEL, לפי DJ Mag. DJ\xa0PERLMAN\nAFROPIANO\n"
    )
    event = ENRICHER.enrich(make(description=text))
    assert event is not None
    assert event.lineup == ["AZVELOS", "rotemx", "LANDAU", "ANSTY", "YAARA RON", "ALON VAINER", "KIPI",
                            "DJ Orel Amos", "DJ PERLMAN"]  # fmt: skip


def test_lineup_under_room_headers() -> None:
    text = (
        "One night. Two rooms.\n\nTHE CEREMONY | 5.11\n\nMAIN ROOM | TEMPLE\n(Hosting A-Z)\nASSAF MICHAEL X ROY HEYMAN\n"
        "EMMA EL SHIR-(LIVE)\nSECRET ROOM | MAINSTREAM\nBENOR\n\nאל תקראו לזה מסיבה.\n~\nCappella\n"
    )
    event = ENRICHER.enrich(make(description=text, venue_name="Cappella"))
    assert event is not None
    assert event.lineup == ["ASSAF MICHAEL", "ROY HEYMAN", "EMMA EL SHIR", "BENOR"]


def test_a_capitals_word_is_not_split_into_known_names() -> None:
    """4.12.2026: "OMIKI: CROSSOVER" listed "CROS" and "SOVER" (both known artists) on 20 listings: an English
    word in capitals is a word, not names glued together."""
    enricher = Enricher(SETTINGS.enrichment, SETTINGS.timezone)
    enricher.learn_artists(["CROS", "SOVER", "MILLERO"])
    assert enricher._unglue("CROSSOVER") == ["CROSSOVER"]
    assert enricher._unglue("AFTERPARTY") == ["AFTERPARTY"]
    assert enricher._unglue("MOSKOMILLEROADARU") == ["MOSKO", "MILLERO", "ADARU"]  # glued names still split


def test_glued_names_split_on_known_artists() -> None:
    enricher = Enricher(SETTINGS.enrichment, SETTINGS.timezone)
    enricher.learn_artists(["MILLERO", "DALI", "Jackie", "MISSTAKEN", "MOSKOMILLEROADARU", "DJ SHAY"])
    text = "LINE UP -\nMOSKOMILLEROADARU\nDALIASKDODI\nJACKIEDERISIUS\nDJ JUDASZMISSTAKENAND MORE TBA\nGOLDSCHLAGER\n"
    event = enricher.enrich(make(description=text))
    assert event is not None
    assert event.lineup == ["MOSKO", "MILLERO", "ADARU", "DALI", "ASKDODI", "JACKIE", "DERISIUS",
                            "DJ JUDASZ", "MISSTAKEN", "GOLDSCHLAGER"]  # fmt: skip


def test_artist_book_learns_and_blocks(tmp_path: Path) -> None:
    db = Database(os.environ["PARTYLINKS_DATABASE__URL"])
    db.create_schema()
    book = ArtistBook(db)
    book.record(["MILLERO", "MILLERO", "Shalos"])
    book.set("OPEN AIR", blocked=True)
    known, blocked = book.load()
    assert known == {"millero", "shalos"} and blocked == {"open air"}
    enricher = Enricher(SETTINGS.enrichment, SETTINGS.timezone)
    enricher.learn_artists(known, blocked)
    event = enricher.enrich(make(description="LINE UP\nMOSKOMILLEROADARU\nOPEN AIR\n"))
    assert event is not None and event.lineup == ["MOSKO", "MILLERO", "ADARU"]


def test_featured_artists_spotted_in_text() -> None:
    enricher = Enricher(SETTINGS.enrichment, SETTINGS.timezone)
    enricher.learn_artists([], featured=["Adam Ten", "Dali", "Melodic", "ko", "עדן בן זקן", "חיים"])
    text = "ערב melodic techno עם ADAM TEN ו-DALI, והפתעה: עדן בן זקן. dali אינו שם; Kobe. חיים טובים"
    event = enricher.enrich(make(title="Kosmos", description=text))
    assert event is not None and event.lineup == ["Adam Ten", "Dali", "עדן בן זקן"]


def test_lineup_timetables_and_one_line_lists() -> None:
    cases = {
        "🎧 LINE UP\n\n23:00 - 00:00 VICTORIA\n00:00 - 01:30 LiniXz\n17:30-18:30SEAN KEE\n\n🫗צייסרים ברחבה": [
            "VICTORIA", "LiniXz", "SEAN KEE"],
        "ליינאפ:\n▰ 11/11\n18:00 - יהונתן בן ארוש (טרב)\n▰ 12/11\n20:00 - רוח אל חליג' (גג)\nכניסה חופשית!": [
            "יהונתן בן ארוש", "רוח אל חליג'"],
        "LINEUP\nRemat Siaq · Tina · Orabi\nTICKETS & ENTRY\nLimited tickets available.": ["Remat Siaq", "Tina", "Orabi"],
        "Line Up:\nPretty Pink, Nat SuPrise, D´Joy und Anija": ["Pretty Pink", "Nat SuPrise", "D´Joy", "Anija"],
        "ליינאפ מוזיקלי 🎶\nGILKO\nDICHTER\n\nנהלים אחרונים:": ["GILKO", "DICHTER"],
    }  # fmt: skip
    for text, lineup in cases.items():
        event = ENRICHER.enrich(make(title="Night", description=text, artists=[]))
        assert event is not None and event.lineup[: len(lineup)] == lineup, (text, event and event.lineup)


def test_past_guests_and_bar_names() -> None:
    enricher = Enricher(SETTINGS.enrichment, SETTINGS.timezone)
    enricher.learn_artists([], featured=["Adam Ten", "Seth Troxler"])
    text = "הערב: ADAM TEN. לאורך השנים אירחו אצלם את Seth Troxler ועוד."
    event = enricher.enrich(make(title="Night", description=text, artists=["OMER BAR", "OPEN BAR"]))
    assert event is not None and event.lineup == ["OMER BAR", "Adam Ten"]


def test_time_categories_in_local_timezone() -> None:
    event = ENRICHER.enrich(make())
    assert event is not None
    assert (str(event.local_date), event.day_of_week, event.time_slot, event.is_weekend) == (
        "2026-10-22", "thursday", "night", True,
    )  # fmt: skip


def test_a_kids_workshop_at_half_past_one_at_night_is_the_afternoon() -> None:
    # Basalon's "סדנת דורודנגו לילדים" (30.11.2026): JSON-LD 2026-12-04T01:30:00+02:00 to 02:45, the text "בשעה 13:30".
    kids = {"title": "סדנת דורודנגו לילדים", "description": "שעת צהרים ביום שישי היא השעה הכי מתאימה למפגש בין הורים וילדים",
            "source_genres": ["kids"]}  # fmt: skip
    event = ENRICHER.enrich(make(start_at=datetime(2026, 12, 3, 23, 30, tzinfo=UTC), end_at=datetime(2026, 12, 4, 0, 45, tzinfo=UTC), **kids))
    assert event is not None and "kids" in event.genres
    assert (event.start_at, event.end_at, event.time_slot) == (
        datetime(2026, 12, 4, 11, 30, tzinfo=UTC), datetime(2026, 12, 4, 12, 45, tzinfo=UTC), "afternoon",
    )  # fmt: skip
    party = ENRICHER.enrich(make(start_at=datetime(2026, 12, 3, 23, 30, tzinfo=UTC), source_genres=["kids", "techno"]))
    assert party is not None and party.start_at == datetime(2026, 12, 3, 23, 30, tzinfo=UTC)  # a party keeps 01:30


def test_genres_from_text_and_declared_types() -> None:
    event = ENRICHER.enrich(make(event_types=["house"]))
    assert event is not None
    assert {"techno", "house", "mainstream", "edm"} <= set(event.genres)


def test_queer_and_lesbian_parties_are_lgbt() -> None:
    for title in ("ישפה ערב חיבורים x מסיבה לסביות קווירית", "ליין קוויר בפלורנטין", "Lesbian night"):
        event = ENRICHER.enrich(make(title=title, description=""))
        assert event is not None and "lgbt" in event.genres, title
    # "גאווה" alone is pride of any kind; "שוגייז" (shoegaze) holds "גייז". Neither is an LGBT event.
    for title in ("קונצרט של זמר עברי וגאווה ישראלית", "להקת שוגייז-רוק"):
        event = ENRICHER.enrich(make(title=title, description=""))
        assert event is not None and "lgbt" not in event.genres, title
    # An audience tag, it keeps the event's own kind (a party stays a party).
    party = ENRICHER.enrich(make(title="מסיבה לסביות קווירית", description=""))
    assert party is not None and {"lgbt", "nightclubs"} <= set(party.genres)


def test_film_text_is_not_read_for_music_genres() -> None:
    drive_in = make(title="קולנוע דרייב אין | 29.10", description="פסקול של ג'אז, יוונית ומוזיקה אלקטרונית")
    event = ENRICHER.enrich(drive_in)
    assert event is not None and event.genres == ["cinema"]
    film = ENRICHER.enrich(make(title="האהבות שלנו", description="", source_genres=["קולנוע"]))
    assert film is not None and film.genres == ["cinema"]


def test_underground_comedy_is_not_electronic() -> None:
    """Berlin's comedy nights were electronic for "Underground-Szene" (29.11.2026)."""
    kalle = make(title="Kallefornia Comedy | Weekend Special", source="eventimlight", source_genres=["comedy & kabarett"],
                 description="gönn dir die besten Comedians der Berliner Underground-Szene, heiße Stand-Up Banger")  # fmt: skip
    tati = make(title="Tati Comedy | NachtPuls", description="Stand-Up Comedy im Tati Goes Underground, Berlin")
    for show in (kalle, tati):
        event = ENRICHER.enrich(show)
        assert event is not None, show.title
        assert "electronic" not in event.genres, event.genres
    rave = ENRICHER.enrich(make(title="Warehouse night", description="Berlin underground rave all night", event_types=[]))
    assert rave is not None and "electronic" in rave.genres  # a party's "underground" still counts


def test_entry_type_free_and_paid() -> None:
    tiers = [TicketTier(name="כניסה חינם עד 23:30", price=Decimal(0)), TicketTier(name="Entry", price=Decimal(80))]
    event = ENRICHER.enrich(make(tickets=tiers))
    assert event is not None
    assert event.entry_type is EntryType.FREE_AND_PAID and event.has_free_entry


def test_sold_out_free_tier_is_not_free_entry() -> None:
    tiers = [
        TicketTier(name="להרשמה חינם עד השעה 00:00", price=Decimal(0), is_sold_out=True),
        TicketTier(name="Entry Ticket", price=Decimal(99)),
    ]
    event = ENRICHER.enrich(make(tickets=tiers))
    assert event is not None
    assert event.entry_type is EntryType.PAID and not event.has_free_entry and event.free_sold_out


def _free_until(name: str, start: datetime, sale_end: datetime | None, end: datetime | None = None) -> datetime | None:
    tiers = [TicketTier(name=name, price=Decimal(0), sale_end=sale_end), TicketTier(name="Entry", price=Decimal(80))]
    event = ENRICHER.enrich(make(tickets=tiers, start_at=start, end_at=end))
    assert event is not None and event.has_free_entry
    return event.free_entry_until


def test_free_entry_until_is_the_tiers_hour_not_the_sale_running_to_the_end() -> None:
    # Zygo's PETTRA • FRIDAY TEL AVIV • 18.12 (30.11.2026): the free tier's sale ends with the night (05:30), its
    # name says until 23:30. The card said "חינם עד 11:00" from its copy whose sale end was the end, 09:00Z.
    night, end = datetime(2026, 12, 18, 21, 0, tzinfo=UTC), datetime(2026, 12, 19, 3, 30, tzinfo=UTC)
    assert _free_until("הרשמה חינם בהגעה עד 23:30", night, end, end) == datetime(2026, 12, 18, 21, 30, tzinfo=UTC)
    junk = datetime(2026, 12, 19, 4, 0, 11, tzinfo=UTC)  # the copy's own 06:00 start and 11:00 end
    assert _free_until("הרשמה חינם בהגעה עד 23:30", junk, datetime(2026, 12, 19, 9, 0, 11, tzinfo=UTC),
                       datetime(2026, 12, 19, 9, 0, 11, tzinfo=UTC)) is None  # fmt: skip
    # GO-OUT's FRIDAY GOAT // 04.12 at 22:30, its free tier on sale until 25.12 14:00: no deadline at all.
    goat = datetime(2026, 12, 4, 20, 30, tzinfo=UTC)
    assert _free_until("FREE ENTRY", goat, datetime(2026, 12, 25, 12, 0, tzinfo=UTC)) is None
    # A real cut-off stays: free registration closing half an hour before the doors.
    assert _free_until("Free", goat, goat - timedelta(minutes=30)) == goat - timedelta(minutes=30)


def test_a_sale_end_every_tier_shares_is_no_free_entry_deadline() -> None:
    # GO-OUT's FRIDAY GOAT // 04.12 (1795425708253, 30.11.2026): 22:30-05:30, every tier (free, 60, 100) on sale
    # until 04:30; the page said "חינם עד 04:30", the free tier's name says until 23:30.
    start, end = datetime(2026, 12, 4, 20, 30, tzinfo=UTC), datetime(2026, 12, 5, 3, 30, tzinfo=UTC)
    closes = datetime(2026, 12, 5, 2, 30, tzinfo=UTC)
    tiers = [
        TicketTier(name="הרשמה חינם בהגעה עד 23:30", price=Decimal(0), sale_end=closes),
        TicketTier(name="כניסה ללא הגבלת שעה", price=Decimal(60), sale_end=closes),
        TicketTier(name="כניסה + דרינק", price=Decimal(100), sale_end=closes),
    ]
    event = ENRICHER.enrich(make(tickets=tiers, start_at=start, end_at=end))
    assert event is not None and event.free_entry_until == datetime(2026, 12, 4, 21, 30, tzinfo=UTC)
    tiers[0] = TicketTier(name="Free", price=Decimal(0), sale_end=closes)  # no hour in the name: none known
    event = ENRICHER.enrich(make(tickets=tiers, start_at=start, end_at=end))
    assert event is not None and event.has_free_entry and event.free_entry_until is None


def test_free_until_text_reads_a_bare_hour_in_the_nights_half_of_the_clock() -> None:
    ten_pm, eleven_pm = datetime(2026, 12, 3, 20, 0, tzinfo=UTC), datetime(2026, 12, 3, 21, 0, tzinfo=UTC)
    far = datetime(2026, 12, 30, tzinfo=UTC)  # the sale end the platform gives: never the deadline
    assert _free_until("חינם עד 11", ten_pm, far) == datetime(2026, 12, 3, 21, 0, tzinfo=UTC)  # 23:00
    assert _free_until("free until 11:30", ten_pm, far) == datetime(2026, 12, 3, 21, 30, tzinfo=UTC)  # 23:30
    assert _free_until("Free entry until 12:30", eleven_pm, far) == datetime(2026, 12, 3, 22, 30, tzinfo=UTC)  # 00:30
    assert _free_until("כניסה חופשית עד 1 בלילה", eleven_pm, far) == datetime(2026, 12, 3, 23, 0, tzinfo=UTC)  # 01:00
    assert _free_until("Free until 11:30 PM", ten_pm, far) == datetime(2026, 12, 3, 21, 30, tzinfo=UTC)
    assert _free_until("כניסה חופשית עד השעה 00:00", eleven_pm, far) == datetime(2026, 12, 3, 22, 0, tzinfo=UTC)
    morning = datetime(2026, 12, 4, 8, 0, tzinfo=UTC)  # 10:00: "עד 12" is noon
    assert _free_until("חינם עד 12", morning, far) == datetime(2026, 12, 4, 10, 0, tzinfo=UTC)
    assert _free_until("חינם לילדים עד גיל 12", ten_pm, far) is None  # an age, not an hour
    assert _free_until("חינם עד 100 הנרשמים", ten_pm, far) is None


def test_sold_out_event_is_not_free_entry() -> None:
    tiers = [TicketTier(name="כניסה חינם", price=Decimal(0), is_sold_out=True)]
    event = ENRICHER.enrich(make(tickets=tiers, is_sold_out=True))
    assert event is not None and not event.has_free_entry


def test_entry_type_from_price_range_without_tiers() -> None:
    event = ENRICHER.enrich(make(min_price=Decimal(100), max_price=Decimal(120)))
    assert event is not None and event.entry_type is EntryType.PAID


def test_one_shekel_ticket_is_free_entry() -> None:
    # A ₪1 "ticket" (free_price_max) is effectively free: free entry, but the real ₪1 stays on the tier.
    event = ENRICHER.enrich(make(tickets=[TicketTier(name="כרטיס", price=Decimal(1))]))
    assert event is not None
    assert event.entry_type is EntryType.FREE and event.has_free_entry
    assert event.tickets[0].is_free and event.min_price == Decimal(1)  # price kept for the buy button


def test_one_shekel_beside_a_real_price_is_free_and_paid() -> None:
    # The ₪1 standup marathon (spotx.fun/e/45kt5hxs): one seller at ₪1, another at ₪49.
    tiers = [TicketTier(name="החל מ-1", price=Decimal(1)), TicketTier(name="FRIENDS", price=Decimal(49))]
    event = ENRICHER.enrich(make(tickets=tiers))
    assert event is not None
    assert event.entry_type is EntryType.FREE_AND_PAID and event.has_free_entry
    assert event.min_price == Decimal(1) and event.max_price == Decimal(49)


def test_one_shekel_without_tiers_is_free_entry() -> None:
    event = ENRICHER.enrich(make(min_price=Decimal(1)))
    assert event is not None and event.entry_type is EntryType.FREE and event.has_free_entry


def test_above_free_price_max_stays_paid() -> None:
    event = ENRICHER.enrich(make(tickets=[TicketTier(name="כרטיס", price=Decimal(2))]))
    assert event is not None and event.entry_type is EntryType.PAID and not event.has_free_entry


def test_pay_at_door_at_one_shekel_is_not_free() -> None:
    # A ₪1 registration paid in cash at the venue is not free entry.
    tiers = [TicketTier(name="כרטיס", price=Decimal(1), pay_at_door=True)]
    event = ENRICHER.enrich(make(tickets=tiers))
    assert event is not None and not event.has_free_entry and not event.tickets[0].is_free


def _online(**overrides: Any) -> bool:
    event = ENRICHER.enrich(make(**overrides))
    assert event is not None
    return "online" in event.genres


def test_online_events_get_their_genre() -> None:
    """A Zoom meeting is told apart from events people go out to (it showed in "perfect evening outside")."""
    assert _online(venue_name="מפגש באפליקציית זום - Zoom", address="מפגש מקוון 1")
    assert _online(venue_name="זום", address="מפגש מקוון 1")
    assert _online(venue_name="ZOOM", address=None)
    assert _online(title="סדנת הורים בזום להורי עירוני ה'", venue_name="הקאמרי")
    assert _online(title='חצות בפריז | ד"ר חיים שפירא מפגש ב-Zoom', venue_name="זום אאוט")
    # Real places named Zoom, and a stage show that is streamed too, are in person.
    assert not _online(venue_name="Zoom", address="Carl-Benz-Str. 21, 60386 Frankfurt am Main, DE")
    assert not _online(venue_name="ZOOM Frankfurt", address="Carl-Benz-Straße 21, 60386 Frankfurt am Main")
    assert not _online(title="קונצרט פסח ביידיש – תוכנית פרונטלית ושידור חי בזום")
    assert not _online(venue_name="בית יזום")


def test_target_city_matching() -> None:
    assert ENRICHER.enrich(make()).in_target_city is True  # type: ignore[union-attr]
    haifa = ENRICHER.enrich(make(address="Haifa, Israel"))  # every city is kept, flagged outside
    assert haifa is not None and haifa.in_target_city is False and haifa.area == "haifa"
    tlv_only = SETTINGS.enrichment.model_copy(update={"target_city": SETTINGS.enrichment.target_city.model_copy(update={"drop_other_cities": True})})
    assert Enricher(tlv_only, SETTINGS.timezone).enrich(make(address="Haifa, Israel")) is None


def test_event_abroad_gets_a_country() -> None:
    """Go-Out sells nights in Rome / Athens: coordinates abroad move them out of the Israeli feed."""
    rome = ENRICHER.enrich(make(address="Via Roma 1, Roma, Italy", latitude=41.9, longitude=12.5))
    assert rome is not None and rome.area == "abroad" and rome.country == "ZZ"
    haifa = ENRICHER.enrich(make(address="Haifa, Israel"))
    assert haifa is not None and haifa.country is None


def test_slugs_are_readable_unique_and_keep_hebrew() -> None:
    a = ENRICHER.enrich(make(title="מסיבת טכנו | Thursday!", venue_name="Moonchild - מון צ'ילד"))
    b = ENRICHER.enrich(make(source_event_id="2", title="מסיבת טכנו | Thursday!"))
    assert a is not None and b is not None
    assert a.slug is not None and a.slug.startswith("מסיבת-טכנו-thursday-2026-10-22-test-")
    assert a.slug != b.slug
    assert a.venue_slug == "moonchild-מון-צ-ילד"


def test_zero_priced_pay_at_door_tier_is_paid_with_price_from_name() -> None:
    tiers = [
        TicketTier(name="\u200fכרטיס מזומן 120", price=Decimal(0)),
        TicketTier(name="רשומים חינם עד 00:30", price=Decimal(0)),
    ]
    event = ENRICHER.enrich(make(tickets=tiers))
    assert event is not None
    cash, free = event.tickets
    assert cash.pay_at_door and cash.price == Decimal(120) and cash.kind.value == "paid"
    assert free.kind.value == "free" and free.price == 0
    assert event.entry_type is EntryType.FREE_AND_PAID and event.max_price == Decimal(120)


def test_free_at_the_door_stays_free() -> None:
    event = ENRICHER.enrich(make(tickets=[TicketTier(name="חינם בכניסה עד 00:00", price=Decimal(0))]))
    assert event is not None and event.tickets[0].kind.value == "free" and not event.tickets[0].pay_at_door


def test_zero_priced_code_redemption_is_not_free_entry() -> None:
    tiers = [
        TicketTier(name="קוד למימוש מועדונים - כרטיס כניסה למוזיאון", price=Decimal(0), is_free=True),
        TicketTier(name="מבוגר", price=Decimal(40)),
    ]
    event = ENRICHER.enrich(make(tickets=tiers))
    assert event is not None and not event.has_free_entry and event.entry_type is EntryType.PAID
    assert event.min_price == Decimal(40)


def test_discount_from_original_price_or_coupon_text() -> None:
    plain = ENRICHER.enrich(make(tickets=[TicketTier(name="רגיל", price=Decimal(80))]))
    cheaper = ENRICHER.enrich(make(tickets=[TicketTier(name="מוקדם", price=Decimal(60), original_price=Decimal(80))]))
    coded = ENRICHER.enrich(make(description="לפרטים נוספים וקוד הנחה שלחו לנו הודעה"))
    assert plain is not None and not plain.has_discount
    assert cheaper is not None and cheaper.has_discount
    assert coded is not None and coded.has_discount


def test_area_by_keyword_then_coordinates() -> None:
    areas = Enricher(SETTINGS.enrichment, SETTINGS.timezone).areas
    # Keyword in the address wins.
    assert areas.match("בארבי", "קיבוץ גלויות 52, תל אביב-יפו", None, None, True) == "south"
    assert areas.match("Gray Club", "אבן גבירול 30", None, None, True) == "center"
    assert areas.match("Cappella", "Cappella, הארבעה, Tel Aviv-Yafo", 32.0698, 34.786, True) == "business"
    # "Tel Aviv-Yafo" in an address must not mean Jaffa.
    assert areas.match("Humble Club", "Rothschild Blvd 19, Tel Aviv-Yafo", 32.0633, 34.7742, True) == "rothschild"
    # No keyword: nearest center within its radius.
    assert areas.match("Moonchild", "Moonchild, Tel Aviv-Yafo", 32.1002, 34.7745, True) == "north"
    assert areas.match("Somewhere", None, 31.0, 35.0, True) is None
    # Outside the target city: the region, by place name (city first), then by coordinates.
    assert areas.match("Lobby Night Club", "מקלף 1, חיפה", 32.789, 34.98, False) == "haifa"
    assert areas.match("Bar", "אחוזה 120", None, None, False, "רעננה") == "sharon"
    assert areas.match("Bar", "Main St", 31.25, 34.79, False) == "negev"
    assert areas.match("Club", "Somewhere", 52.37, 4.9, False) == "abroad"
    assert areas.match("Club", None, None, None, False, "Amsterdam") == "abroad"
    assert areas.match("Club", None, None, None, False) == "outside"


def test_hebrew_city_names_match_whole_words_only() -> None:
    def city(**fields: object) -> bool | None:
        event = ENRICHER.enrich(make(**({"address": None} | fields)))
        return False if event is None else event.in_target_city  # None = dropped as another city

    assert city(city="ראשון לציון", venue_name="פטיפון בר ראשון לציון") is False  # "יפו" inside "פטיפון"
    assert city(venue_name="מסיבה ביפו העתיקה") is True  # attached prefix letter
    assert city(address="שדרות רוטשילד 24, תל אביב-יפו") is True
    assert city(venue_name="הודנא בר, ת\"א") is True


def test_hebrew_genre_words_match_whole_words_only() -> None:
    lecture = make(title="קפה דעת", description="האתגרים החברתיים והטכנולוגיים של ישראל")
    assert "techno" not in ENRICHER._detect_genres(lecture)  # "טכנו" inside "טכנולוגיים"
    party = make(title="FRIDAY", description="והטכנו הכי טוב בעיר")
    assert "techno" in ENRICHER._detect_genres(party)  # attached prefixes still count
    # "techno-" hyphened to a word is a prefix ("טכנו-באנאלי"): a futurist's lecture, not a party.
    talk = make(title="טכנולוגיות שישנו את העולם", description="ללא שמץ של שיווק טכנו-באנאלי, ד\"ר רועי צזנה")
    assert "techno" not in ENRICHER._detect_genres(talk)
    for title in ("מסיבת טכנו", "ערב בטכנו", "TECHNO NIGHT", "טכנו - האוס"):
        assert "techno" in ENRICHER._detect_genres(make(title=title, description="")), title


def test_bring_the_house_down_is_not_house_music() -> None:
    # Shabak at Barby (secrettelaviv, 2.12.2026) was tagged house from this English idiom.
    gig = make(title="Shabak", description="The Yavne legends are hitting the Barby stage to bring the house down.")
    assert "house" not in ENRICHER._detect_genres(gig)
    drinks = make(title="Friday", description="First drink on the house")
    assert "house" not in ENRICHER._detect_genres(drinks)
    assert "house" in ENRICHER._detect_genres(make(title="Friday", description="deep house all night"))


def test_a_names_hebrew_geresh_is_kept() -> None:
    # "שבק ס׳" was saved as "שבק ס" (secrettelaviv, 2.12.2026): the geresh is part of the name.
    assert ENRICHER._as_name("שבק ס׳") == "שבק ס׳"
    assert ENRICHER._as_name("שב״ק ס׳") == "שב״ק ס׳"
    assert ENRICHER._as_name("★ Shabak ★") == "Shabak"


def test_ballroom_dancing_from_its_own_words_only() -> None:
    def ballroom(title: str, description: str = "") -> bool:
        return "ballroom" in ENRICHER._detect_genres(make(title=title, description=description))

    assert ballroom("ערב ריקודים סלוניים בדיזנגוף")
    assert ballroom("מסיבת ריקודי סלון", "וואלס, טנגו ופוקסטרוט")
    assert ballroom("Tango del Sur", "Argentine tango night")
    assert not ballroom("James Kennedy At Clarendon Ballroom")  # a venue
    # A Strauss waltz and a Piazzolla tango in a concert are not a dance night.
    assert not ballroom("הפילהרמונית: שטראוס", "וואלסים מווינה וטנגו של פיאצולה")


def test_adult_nightlife_genres_from_strong_phrases_only() -> None:
    adult = {"liberal", "kink", "sensual", "gender_balance"}

    def found(title: str, description: str) -> set[str]:
        return adult & set(ENRICHER._detect_genres(make(title=title, description=description)))

    line = "אהבה ליברליות 👑\nבעלי ליין הבדסמ המאנצ'-פליי\nמקדמים את הקהילה הליברלית בישראל\nחילופי זוגות, בדסמ"
    assert found("מסיבה בחמישי", line) == {"liberal", "kink"}
    assert found("SINNERS & SAINTS FETISH PLAY PARTY", "קוד לבוש לטקס ועור") == {"kink"}
    assert found("ערב טנטרה לזוגות", "") == {"sensual"}
    assert found("Friday Night", "הכניסה באיזון מגדרי, זוגות ורווקות") == {"gender_balance"}
    # A hammer, Edvard Munch, liberal politics and a "sensual" salsa show are none of them.
    assert found("נגרות לילדים", "מביאים פטיש ומסמרים") == set()
    assert found("The Scream: Edvard Munch", "") == set()
    assert found("הרצאה", "הציונות הליברלית ועתידה") == set()
    assert found("לילות הוואנה", "מופע חושני של סלסה, תלבושות לטקס") == set()
    # Seen on prod: a stand-up topic, a play's politics and a dance review.
    assert found("אלה קנבסקי | סטנדאפ", "הורים גרושים, פוליאמוריה, לגדול בבית רוסי") == set()
    assert found("בית ברנרדה אלבה", "נחשב לדמות מסוכנת בשל דעותיו הליברליות") == set()
    assert found("להקת PHILDANCO", "טכניקה איתנה כסלע ואקרובטיקה ארוטית") == set()
    assert found("INSANE 🪩 מסיבת נוסטלגיה ליברלית!", "") == {"liberal"}


def test_talk_takes_no_genres_from_its_description() -> None:
    talk = make(title="הרצאה - ריקוד המכונה", description="כך נולדו ההיפ הופ, ההאוס והטכנו")
    assert ENRICHER._detect_genres(talk) == ["lectures"]  # a lecture by its title; no music from its text
    # A lecture by its source's category (tel-aviv.gov.il): its guest "a techno singer" is not its genre.
    podcast = make(title="\"מדברים על זה\" - פודקאסט LIVE על הבמה", description="ענבל גוריאל - זמרת טכנו ויוצרת",
                   source_genres=["הרצאות סיורים והעשרה", "הרצאות והעשרה"])
    assert "techno" not in ENRICHER._detect_genres(podcast)


def test_named_region_overrides_far_coordinates() -> None:
    areas = ENRICHER.areas
    assert areas.contradicts(None, "פילוסוף קיבוץ הגושרים", None, 30.99, 35.35)  # placed in the Negev
    assert not areas.contradicts(None, "פילוסוף קיבוץ הגושרים", None, 33.22, 35.62)


def test_tech_event_text_gives_tech_genres_not_music() -> None:
    from partylinks.config import get_settings
    from partylinks.enrichment import Enricher
    from partylinks.models import ScrapedEvent

    settings = get_settings()
    enricher = Enricher(settings.enrichment, settings.timezone)

    def genres(title: str, description: str, declared: list[str]) -> list[str]:
        event = ScrapedEvent(source="x", source_event_id="1", url="https://example.com", title=title,
                             description=description, event_types=declared)  # fmt: skip
        return enricher._detect_genres(event)

    meetup = genres("Founders night", "Israeli startup founders talk GenAI and kubernetes", ["Technology"])
    assert meetup == ["ai", "cloud_devops", "hi_tech", "startups"]  # not "israeli"
    assert genres("AI night", "", ["AI"]) == ["ai"]  # "ai" trusted only when declared
    assert "ai" not in genres("Rave", "AI generated visuals all night, techno", [])
    assert genres("מסיבה ישראלית", "להיטים ישראליים", []) == ["israeli", "mainstream"]


def test_words_in_passing_are_no_genres() -> None:
    def genres(title: str, description: str, declared: tuple[str, ...] = ()) -> list[str]:
        return ENRICHER._detect_genres(make(title=title, description=description, source_genres=list(declared)))

    # Real listings (October 2026) that were tagged by a word in passing.
    smurfs = genres("הדרדסים ההצגה", "הדמויות שכבשו את מסכי הטלוויזיה והקולנוע\nיזמים ומפיקים ראשיים: דוריס", ("הצגות ילדים",))
    assert smurfs == ["kids", "theatre"]  # its declared category; not cinema, not startups
    assert genres("נישואים גרעיניים", "קומדיה זוגית. יש להציג את הכרטיס האלקטרוני בכניסה") == ["theatre"]  # a comedy play; not electronic
    assert genres("מנגינה של סתיו", "התמונה נוצרה בבינה מלאכותית.") == []
    assert genres("Cold Brew workshop", "🇮🇱 עברית\nיואב, איש דאטה ביום") == ["workshops"]  # by its title; not data (a day job) or Israeli (a language)
    assert genres("Classico screening", "המשחק: דור רומנו, סול כהן רוזנברג") == []  # Sol is a name
    assert genres("Pilots party", "כל שבוע, למעט ערבי אלכוהול חופשי") == ["nightclubs"]  # "ערבי": evenings, not Arabic
    # Tech from the title still counts; the description only for declared tech events.
    assert "ai" in genres("בינה מלאכותית | היכרות עם מודל שפה", "")
    assert "startups" in genres("Founders night", "startup founders meet", ("hi-tech",))
    assert "electronic" in genres("Skazi", "מסיבה אלקטרונית עד הבוקר")
    assert "stand_up" in genres("Comedy night", "", ("קומדיה",))  # comedy declared by the source


def test_end_before_start_is_the_next_day_or_unknown() -> None:
    start = datetime(2026, 10, 29, 20, 30, tzinfo=UTC)
    assert make(start_at=start, end_at=datetime(2026, 10, 29, 1, 0, tzinfo=UTC)).end_at == datetime(2026, 10, 30, 1, 0, tzinfo=UTC)
    assert make(start_at=start, end_at=start).end_at is None  # end = start (HappyTLV's endDate): no end, not 24 hours
    assert make(start_at=start, end_at=datetime(2026, 10, 20, tzinfo=UTC)).end_at is None  # days before: unknown


def test_no_event_is_stored_without_an_end() -> None:
    """Owner's rule (10.12.2026): a missing end is 3 hours after the start, never past the start's own day."""
    from zoneinfo import ZoneInfo

    il = ZoneInfo("Asia/Jerusalem")
    def end(start: datetime, **kw: Any) -> datetime | None:
        enriched = ENRICHER.enrich(make(start_at=start, **kw))
        assert enriched is not None
        return enriched.end_at

    assert end(datetime(2026, 12, 20, 20, 0, tzinfo=il)) == datetime(2026, 12, 20, 23, 0, tzinfo=il)
    assert end(datetime(2026, 12, 20, 22, 30, tzinfo=il)) == datetime(2026, 12, 20, 23, 59, tzinfo=il)  # not 01:30
    start = datetime(2026, 12, 20, 21, 0, tzinfo=il)
    assert end(start, end_at=start) == datetime(2026, 12, 21, 0, 0, tzinfo=il) - timedelta(minutes=1)  # HappyTLV end = start
    assert end(datetime(2026, 12, 20, tzinfo=il), time_known=False) == datetime(2026, 12, 20, 23, 59, tzinfo=il)
    assert end(start, end_at=datetime(2026, 12, 21, 2, 0, tzinfo=il)) == datetime(2026, 12, 21, 2, 0, tzinfo=il)  # a real end stays
    ny = ZoneInfo("America/New_York")  # abroad: the venue's own calendar day, not Israel's
    late = datetime(2026, 12, 20, 22, 30, tzinfo=ny)
    assert end(late, city="New York", country="US") == datetime(2026, 12, 20, 23, 59, tzinfo=ny)


def test_verbs_and_pop_ups_are_no_genres() -> None:
    assert "conference" not in ENRICHER._detect_genres(make(title="BAMESHEK", description="אפשר להכנס עד 23:00"))
    assert "pop" not in ENRICHER._detect_genres(make(title="Avenue Matcha Pop-Up & Party", description=""))


def test_featured_artist_matched_across_dotless_i_does_not_fail_the_event() -> None:
    """Case-insensitive regex matches "YILDIRIM" to "Yıldırım", whose casefold differs (production KeyError)."""
    enricher = Enricher(SETTINGS.enrichment, SETTINGS.timezone)
    enricher.learn_artists([], featured=["Derya Yıldırım"])
    event = enricher.enrich(make(title="DERYA YILDIRIM & GRUP ŞIMŞEK", description=""))
    assert event is not None and len(event.lineup) == 1 and event.lineup[0].casefold().startswith("derya")


def test_an_event_without_coordinates_takes_its_towns_region_or_abroad() -> None:
    settings = get_settings()
    areas = Enricher(settings.enrichment, settings.timezone).areas
    assert areas.match("אולם המופעים", None, None, None, False, "חריש") == "sharon"  # GeoNames centre of the town
    assert areas.match("San Siro", None, None, None, False, "Milan") == "abroad"  # a big city abroad
    assert areas.match(None, "DE", None, None, False, None, "DE") == "abroad"  # only a country, not Israel
    assert areas.match(None, None, None, None, None, None, "MT") == "abroad"  # no place at all, but the country


def test_real_misplaced_regions_november_2026() -> None:
    settings = get_settings()
    enricher = Enricher(settings.enrichment, settings.timezone)
    areas = enricher.areas
    # Harish's library on "רחוב לוטם" (a Galilee kibbutz too), no coordinates: the town decides.
    assert areas.match("הספרייה העירונית - רחוב לוטם 1", None, None, None, False, "חריש") == "sharon"
    # Shoham's hall on "שדרות עמק איילון": a boulevard, not Sderot.
    assert areas.match("מרכז אמנויות הבמה שוהם", "שדרות עמק איילון 47", 32.0, 34.9457, False, "שהם") == "gush_dan"
    assert areas.match("קפה גרג", "קניון הרים, צומת גוש עציון", 31.645, 35.131, False, "גוש עציון") == "jerusalem"
    # Jaffa Road in Jerusalem is not Jaffa in Tel Aviv.
    assert enricher.in_target_city("ירושלים", "יפו, ירושלים", None) is False
    assert enricher.in_target_city("תל אביב", "יפו 10", None) is True


def test_fallback_words_only_when_nothing_else_names_a_genre() -> None:
    show = make(title="אגממנון", description="ההצגה בבימוי ... שחקנים: ...")
    assert ENRICHER._detect_genres(show) == ["theatre"]
    party = make(title="Techno night", description="סדנה לפני המסיבה")
    assert ENRICHER._detect_genres(party) == ["techno"]  # the fallback "סדנה" is not read: techno was found


def test_a_sources_usual_kind_only_when_its_words_name_none() -> None:
    hall = make(source="smarticket", title="אגממנון", description="")
    assert ENRICHER._detect_genres(hall) == ["culture"]  # a culture hall's show, title alone
    concert = make(source="smarticket", title="תזמורת ירושלים - איציק קלה", description="")
    assert ENRICHER._detect_genres(concert) == ["live_show"]  # its own word beats the hall's default


def test_a_catch_all_source_category_adds_no_genres() -> None:
    # Tel Aviv municipality: "אמנות" / "מוזיקה" / "קלאסית" in the catch-all's name are not the class's kinds.
    event = make(title="מחול עכשווי עם רוני חדש", description="", source_genres=["מחול אמנות ומוזיקה (קלאסית, ג'ז)", "מחול"])
    assert ENRICHER._detect_genres(event) == ["dance"]


def test_a_box_offices_theatre_halls_shelf_is_no_genre() -> None:
    """Makefet (Petah Tikva) files every show in its theatre halls under "תיאטראות": stand-up and concerts
    read theatre (80 shows, 15.12.2026). A play's own title still says so."""
    def genres(title: str) -> list[str]:
        return ENRICHER._detect_genres(make(source="smarticket", title=title, description="", source_genres=["תיאטראות"]))

    assert genres("קובי מימון סטנדאפ בתאטרון הבית גולדה") == ["stand_up"]
    assert genres("איילת מטיילת - הצגה חדשה בתאטרון הבית גולדה") == ["theatre"]
    assert genres("״רק בגלל הרוח״ – הצגת יחיד עוצמתית ומטלטלת במועדון הגולה") == ["theatre"]


def test_a_ticket_management_page_is_not_an_event() -> None:
    assert ENRICHER.enrich(make(title="MAKE SENSE | Ticket Management")) is None


def test_a_lineup_has_no_placeholders_or_one_act_twice() -> None:
    event = ENRICHER.enrich(make(title="MAKE SENSE", description="", artists=["Adam Ten", "Yamaguchi", "Special Guest", "YAMAGUCCI", "Draco", "Dor Danino"]))
    assert event is not None and event.lineup == ["Adam Ten", "Yamaguchi", "Draco", "Dor Danino"]


def test_social_profile_is_never_a_purchase_link() -> None:
    post = ENRICHER.enrich(make(extra={"purchase_url": "https://www.instagram.com/p/abc/"}))
    seller = ENRICHER.enrich(make(extra={"purchase_url": "https://live.tickchak.co.il/e/1"}))
    assert post is not None and "purchase_url" not in post.extra
    assert seller is not None and seller.extra["purchase_url"] == "https://live.tickchak.co.il/e/1"


def test_a_synopsis_in_the_venue_field_is_no_venue() -> None:
    from datetime import UTC, datetime, timedelta

    from partylinks.config import Settings
    from partylinks.enrichment import Enricher
    from partylinks.models import ScrapedEvent

    settings = Settings(scheduler={"enabled": False})
    event = ScrapedEvent(
        source="makore", source_event_id="x", url="https://makore.example/x", title="ראשון + סרט: תרקדי איתי",
        start_at=datetime.now(UTC) + timedelta(days=2), city="הוד השרון",
        venue_name="ראשון פלוס סרט: תרקדי איתי " + "טוני הוא נהג הסעות של בית ספר יסודי בפרבר צרפתי מנומנם, " * 4,
    )
    enriched = Enricher(settings.enrichment, settings.timezone).enrich(event)
    assert enriched is not None and enriched.venue_name is None


def test_free_words_in_any_source_text_mark_the_event_free() -> None:
    """The same rule for every scraper: "הכניסה חופשית" / "כניסה חינם" / "ללא עלות" with no paid ticket is free."""
    for text in ("מרתון החלפות.\n\nהכניסה חופשית.", "ערב שירה, כניסה חינם", "ההשתתפות ללא עלות", "Free entry, RSVP"):
        event = ENRICHER.enrich(make(title="ערב בקהילה", description=text))
        assert event is not None and event.entry_type is EntryType.FREE and event.has_free_entry, text
        assert event.min_price == 0
    # "Free for kids" next to a paid ticket is free and paid; a sold-out event stays sold out; unrelated "חינם" is not entry.
    paid = ENRICHER.enrich(make(description="הכניסה חופשית לילדים", tickets=[TicketTier(name="מבוגר", price=Decimal(60))]))
    assert paid is not None and paid.entry_type is EntryType.FREE_AND_PAID and paid.min_price == 60
    gone = ENRICHER.enrich(make(description="הכניסה חופשית", is_sold_out=True))
    assert gone is not None and not gone.has_free_entry
    parking = ENRICHER.enrich(make(title="הופעה", description="חניה חינם ליד האולם"))
    assert parking is not None and parking.entry_type is EntryType.UNKNOWN


def test_free_words_that_are_not_free_entry() -> None:
    from partylinks.scrapers.text_prices import says_free

    assert says_free("המפגש כולל פעילות חופשית, חוג תנועה") is False  # free play
    assert says_free("כרטיס הכניסה כולל טעימה חופשית ממגוון היינות") is False
    assert says_free("הצגות, הופעות, סיורים ללא תשלום, הטבות בעסקים") is False
    assert says_free("ילדים עד גיל 12 נכנסים ללא תשלום") is False and says_free("הטיפולים הניתנים ללא עלות") is False
    assert says_free("הכניסה למתחם הכנס חופשית") and says_free("ההשתתפות ללא עלות, אך מותנית בהרשמה")
    assert says_free("הרשמה חינם שישי באטלנטה") and says_free("הכניסה אליה חופשית")


def test_free_for_one_group_is_free_and_paid_never_all_free() -> None:
    for text in ("ילדים עד גיל 12 נכנסים ללא תשלום.", "הכניסה חינם לילדים", "חינם לתושבי העיר", "הכניסה חופשית לחיילים"):
        event = ENRICHER.enrich(make(title="יום כיף", description=text))
        assert event is not None and event.entry_type is EntryType.FREE_AND_PAID, text
        assert event.min_price is None  # no "from 0 ₪": only the group goes free
    kids = ENRICHER.enrich(make(description="ילדים חינם", tickets=[TicketTier(name="מבוגר", price=Decimal(60))]))
    assert kids is not None and kids.entry_type is EntryType.FREE_AND_PAID and kids.min_price == 60


def test_common_words_are_not_spotted_as_artists() -> None:
    """Curated one-word names that are plain words ("Love", "Winter") come only from a source's own lineup."""
    enricher = Enricher(SETTINGS.enrichment, SETTINGS.timezone)
    enricher.learn_artists([], featured=["Love", "Winter", "Blue", "Fisher", "Anyma"])
    event = enricher.enrich(make(title="I LOVE COLLEGE PARTIES", description="Winter Dreams with FISHER and Anyma. Rhapsody in Blue"))
    assert event is not None and event.lineup == ["Fisher", "Anyma"]
    listed = enricher.enrich(make(title="Boat party", description="", artists=["DJ WILD", "Love"]))
    assert listed is not None and "Love" in listed.lineup


def test_new_categories_add_to_an_events_kind_never_replace_it() -> None:
    def genres(title: str, description: str = "", source: str = "test", declared: list[str] | None = None) -> set[str]:
        event = make(title=title, description=description, source=source, source_genres=declared or [])
        return set(ENRICHER._detect_genres(event))

    # Seen in the Nov 2026 audit: a museum tour lost "tours" / "exhibitions" to "museums" alone.
    assert {"museums", "tours", "exhibitions"} <= genres("סיור במוזיאון - עברית")
    assert {"seniors", "lectures"} <= genres("הרצאה לאזרחים ותיקים: עיצוב הבית")
    assert {"musicals", "theatre"} <= genres("המחזמר פיטר פן")
    assert genres("מרתון סטנדאפ עם כוכבי הקומדי בר") & {"running"} == set()  # a comedy night, not a race
    assert "russian" in genres("Концерт: Семён Слепаков")
    assert "russian" not in genres("מופע חנוכה", "Праздничный концерт для всей семьи")  # OGO's translation
    assert "english" not in genres("איש הגשם", "Performances with English subtitles, in English too")
    assert "drag_cabaret" not in genres("Cabaret Extra! Centre Pompidou", declared=["kabarett"])
    assert "women_only" not in genres("מסיבה", "הכניסה לזוגות ונשים בלבד")
    assert "singles_dating" in genres("ערב היכרויות לרווקים ורווקות")

def test_public_tenders_are_not_events() -> None:
    # Ashdod's municipal company sells tender documents through OGO / Smarticket (Nov 2026).
    assert ENRICHER.enrich(make(title="מכרז פומבי מס' 10/2026")) is None
    assert ENRICHER.enrich(make(title="כנס תורת המכרזים")) is not None


def test_a_sderot_boulevard_is_a_street_not_the_town() -> None:
    """Basalon's "דואר נורדיה, שדרות נורדיה, נורדיה" (moshav Nordia) was filed under Sderot (29.11.2026)."""
    city = ENRICHER.canonical_city
    assert city(None, "דואר נורדיה, שדרות נורדיה, נורדיה", None) != "שדרות"
    assert city(None, "שדרות רוטשילד 12, תל אביב", None) == "תל אביב"
    assert city(None, "שדרות בן גוריון 5, שדרות", None) == "שדרות"  # the town ends the address
    assert city(None, 'מתנ"ס שדרות', None) == city("שדרות", None, None) == "שדרות"


def test_a_council_named_after_a_town_is_not_the_town() -> None:
    """Paykal's "מועצה אזורית חבל מודיעין" shows were filed under Modi'in (29.11.2026)."""
    city = ENRICHER.canonical_city
    assert city("מועצה אזורית חבל מודיעין", None, None) == "חבל מודיעין"
    assert city("מועצה אזורית חבל יבנה", None, None) == "חבל יבנה"
    assert city("חוף אשקלון", None, None) == "חוף אשקלון"
    assert city("מודיעין", None, None) == "מודיעין"  # the town itself still is
    assert city("מועצה אזורית חוף השרון", None, None) == "חוף השרון"
