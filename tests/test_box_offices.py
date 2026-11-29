"""Box offices: each Smarticket tenant counted by the host of its events' URLs (no database needed)."""

from __future__ import annotations

from typing import Any

from partylinks.box_offices import box_offices
from partylinks.scrapers.smarticket import SmarticketSettings, SmarticketTenant

SETTINGS = SmarticketSettings(
    cron="8 */4 * * *",
    tenant_domain="smarticket.co.il",
    shows_path="/api/shows",
    event_page_path="/event/{id}",
    uploads_path="/uploads/",
    calendar_path="/api/show_theater/get_events_calendar",
    tenants=[
        SmarticketTenant(host="htk", venue_name="היכל התרבות כרמיאל", city="כרמיאל"),
        SmarticketTenant(host="tickets.raanana.muni.il", venue_name="רעננה", city="רעננה"),
        SmarticketTenant(host="dolev", venue_name='מתנ"ס קריית אונו'),
    ],
)


class _Session:
    def __init__(self, rows: list[tuple[str, str]], source: str = "smarticket") -> None:
        # (group, url) rows of one source -> the query's (source, group, url, city, organizer) rows
        self.rows = [(source, *r, None, None) if len(r) == 2 else r for r in rows]

    def execute(self, _: Any) -> _Session:
        return self

    def all(self) -> list[Any]:
        return self.rows


def test_counts_each_event_group_once_per_tenant() -> None:
    rows = [
        ("g1", "https://htk.smarticket.co.il/event/1"),
        ("g1", "https://htk.smarticket.co.il/event/1"),  # the same group twice: one event
        ("g2", "https://htk.smarticket.co.il/event/2"),
        ("g3", "https://tickets.raanana.muni.il/event/9"),
    ]
    offices = box_offices(_Session(rows), {"smarticket": SETTINGS})  # type: ignore[arg-type]
    assert [(o.name, o.events, o.url) for o in offices] == [
        ("היכל התרבות כרמיאל", 2, "https://htk.smarticket.co.il"),
        ("רעננה", 1, "https://tickets.raanana.muni.il"),
        ('מתנ"ס קריית אונו', 0, "https://dolev.smarticket.co.il"),  # no upcoming events yet: still listed
    ]
    assert offices[0].city == "כרמיאל" and offices[2].city is None


def test_no_smarticket_source_no_offices() -> None:
    assert box_offices(_Session([]), {}) == []  # type: ignore[arg-type]
    off = SETTINGS.model_copy(update={"enabled": False})
    assert box_offices(_Session([]), {"smarticket": off}) == []  # type: ignore[arg-type]


def test_pres_hosts_and_city_sites_are_stores_too() -> None:
    from partylinks.scrapers.munievents import MuniEventsSettings, MuniSite
    from partylinks.scrapers.pres import PresHost, PresSettings

    pres = PresSettings(
        cron="1 * * * *",
        presentations_path="/api/presentations/",
        features_path="/api/features/",
        ticket_groups_path="/api/presentations/{id}/ticketGroups",
        event_page_path="/order/{id}",
        hosts=[PresHost(key="muza", url="https://muza.pres.global", venue="מוזיאון ארץ ישראל", city="תל אביב")],
    )
    muni = MuniEventsSettings(cron="2 * * * *", sites=[MuniSite(url="https://www.eilat.muni.il", city="אילת")])
    rows = [("g1", "https://muza.pres.global/order/7")]
    offices = box_offices(_Session(rows, "pres"), {"pres": pres, "munievents": muni})  # type: ignore[arg-type]
    assert [(o.source, o.name, o.city, o.url, o.events) for o in offices] == [
        ("pres", "מוזיאון ארץ ישראל", "תל אביב", "https://muza.pres.global", 1),
        ("munievents", "עיריית אילת", "אילת", "https://www.eilat.muni.il", 0),  # MUZA's event is not Eilat's
    ]


def test_path_branch_and_seller_host_stores() -> None:
    from partylinks.config import get_settings
    from partylinks.scrapers import configured_sources
    from partylinks.scrapers.grayclub import GrayclubSettings
    from partylinks.scrapers.tickettailor import TicketTailorSettings

    real = configured_sources(get_settings())
    tt = TicketTailorSettings.model_validate(
        {**real["tickettailor"].model_dump(), "organizers": ["gilliaptercomedy", "kii"]}
    )
    gray = GrayclubSettings.model_validate(
        {**real["grayclub"].model_dump(), "site_url": "https://grayclub.co.il",
         "branches": [{"path": "/gray-yehud/", "city": "יהוד"}, {"path": "/gray-tlv/", "city": "תל אביב-יפו"}]}
    )  # fmt: skip
    rows: list[Any] = [
        ("tickettailor", "g1", "https://www.tickettailor.com/events/gilliaptercomedy/1", None, "GILLI APTER COMEDY"),
        ("tickettailor", "g2", "https://www.tickettailor.com/events/gilliaptercomedy/2", None, "GILLI APTER COMEDY"),
        ("grayclub", "g3", "https://grayclub.co.il/event/1/2/", "תל אביב", None),
        ("grayclub", "g4", "https://grayclub.co.il/event/1/3/", "יהוד", None),
    ]
    rows += [
        ("cinematheque_tlv", f"c{i}", f"https://tickets.seller.example.co.il/order/{i}", "תל אביב", None)
        for i in range(12)
    ]
    rows += [("cinematheque_tlv", "c99", "https://www.cinema.co.il/event/99", "תל אביב", None)]  # its own site
    rows += [
        ("tickettailor", f"y{i}", f"https://grayclub.co.il/event/9/{i}/", None, None) for i in range(11)
    ]  # Gray's own site
    rows += [("tickettailor", f"x{i}", f"https://www.tickettailor.com/events/other/{i}", None, None) for i in range(3)]
    cin = real["cinematheque_tlv"]  # site_url www.cinema.co.il
    sources: dict[str, Any] = {"tickettailor": tt, "grayclub": gray, "cinematheque_tlv": cin}
    offices = {o.url: o for o in box_offices(_Session(rows), sources)}  # type: ignore[arg-type]
    gilli = offices["https://www.tickettailor.com/events/gilliaptercomedy"]
    assert (gilli.name, gilli.events) == ("GILLI APTER COMEDY", 2)
    assert offices["https://www.tickettailor.com/events/kii"].events == 0  # still listed
    assert offices["https://grayclub.co.il/gray-tlv/"].events == 1  # "תל אביב" is "תל אביב-יפו"
    assert offices["https://grayclub.co.il/gray-yehud/"].name == "Gray Club יהוד"
    seller = offices["https://tickets.seller.example.co.il"]
    assert (seller.source, seller.events, seller.city) == ("cinematheque_tlv", 12, "תל אביב")
    assert "https://www.cinema.co.il" not in offices  # the source's own site is no extra store
    assert "https://grayclub.co.il" not in offices  # another source's own site: a store already
    assert "https://www.tickettailor.com" not in offices  # 3 events of an unlisted organizer: below the floor


def test_brand_front_doors_and_tenants() -> None:
    from partylinks.box_offices import _brand

    assert _brand("eventbrite.co.uk") == ("eventbrite", True)
    assert _brand("eventbrite.com.au") == ("eventbrite", True)
    assert _brand("tickchak.co.il") == _brand("live.tickchak.co.il") == ("tickchak", True)
    assert _brand("gveret-rabia.tickchak.co.il") == ("tickchak", False)  # a producer's own box office


def test_city_site_sold_by_another_sources_box_office() -> None:
    """Yavne's calendar links every event to the Smarticket halls (``sold_by``), which munievents skips: the
    store counts those halls' events, each group once, not a misleading 0. "www." or not: one host."""
    from partylinks.scrapers.munievents import MuniEventsSettings, MuniSite

    muni = MuniEventsSettings(
        cron="2 * * * *",
        sites=[
            MuniSite(
                url="https://www.yavne.muni.il", city="יבנה", sold_by=["htk.smarticket.co.il", "www.htyavne.co.il"]
            ),
            MuniSite(url="https://www.beer-tuvia.org.il", city="באר טוביה"),
        ],
    )
    rows: list[Any] = [
        ("smarticket", "g1", "https://htk.smarticket.co.il/event/1", None, None),
        ("smarticket", "g2", "https://htk.smarticket.co.il/event/2", None, None),
        ("smarticket", "g2", "https://htyavne.co.il/event/2", None, None),  # the same group on the other hall
        ("smarticket", "g3", "https://tickets.raanana.muni.il/event/3", None, None),  # not Yavne's
        ("munievents", "g4", "https://beer-tuvia.org.il/899/", None, None),  # the feed's link has no "www."
    ]
    offices = {o.url: o for o in box_offices(_Session(rows), {"smarticket": SETTINGS, "munievents": muni})}  # type: ignore[arg-type]
    assert offices["https://www.yavne.muni.il"].events == 2
    assert offices["https://htk.smarticket.co.il"].events == 2  # the hall keeps its own count
    assert offices["https://www.beer-tuvia.org.il"].events == 1


def test_configured_sold_by_hosts_are_box_offices_we_read() -> None:
    """Every ``sold_by`` host is a store or site another enabled source reads (a typo would count nothing)."""
    from partylinks.box_offices import _hosts, _site_hosts, sold_by
    from partylinks.config import get_settings
    from partylinks.scrapers import configured_sources

    sources = {n: s for n, s in configured_sources(get_settings()).items() if s.enabled}
    stores = {h.lower().removeprefix("www.") for s in sources.values() for h, _, _ in _hosts(s)}
    stores |= {h.lower() for s in sources.values() for h in _site_hosts(s)}  # a source's own site (tarbut-nz.co.il)
    claimed = {h: hosts for s in sources.values() for h, hosts in sold_by(s).items()}
    assert claimed, "no sold_by in config"
    missing = {h: x for h, hosts in claimed.items() for x in hosts if x.lower().removeprefix("www.") not in stores}
    assert not missing


def test_empty_sites_of_a_source_leave_out_sites_sold_elsewhere() -> None:
    """The after-run check: configured sites with no upcoming event, except those ``sold_by`` another source."""
    from partylinks.box_offices import empty_offices
    from partylinks.scrapers.munievents import MuniEventsSettings, MuniSite

    muni = MuniEventsSettings(
        cron="2 * * * *",
        sites=[
            MuniSite(url="https://www.yavne.muni.il", city="יבנה", sold_by=["yavne-matnasim.smarticket.co.il"]),
            MuniSite(url="https://www.nzc.org.il", city="נס ציונה"),
            MuniSite(url="https://www.beer-tuvia.org.il", city="באר טוביה"),
        ],
    )
    rows = [("g1", "https://beer-tuvia.org.il/899/")]
    assert empty_offices(_Session(rows, "munievents"), "munievents", muni) == ["www.nzc.org.il"]  # type: ignore[arg-type]
    assert empty_offices(_Session([]), "smarticket", SETTINGS.model_copy(update={"enabled": False})) == []  # type: ignore[arg-type]
