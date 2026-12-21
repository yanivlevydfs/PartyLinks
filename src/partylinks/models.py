"""Source-agnostic event model every scraper must produce."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Any

from pydantic import (
    BaseModel,
    BeforeValidator,
    Field,
    HttpUrl,
    computed_field,
    field_validator,
    model_validator,
)

from partylinks.artists import ArtistProfile
from partylinks.parsing import TidyText, TitleText, is_site_logo

# The genre of an online-only event (Zoom, a webinar): no place to go out to, so never "open now", on the map
# or in a weather row (enrichment.Enricher._is_online, settings enrichment.online_*).
ONLINE_GENRE = "online"
# extra key: the event's other addresses on its own site (Tzkrti's "/en/event/<slug>" for "/en/checkout/<id>"),
# so a guide's link to one of them finds it (dedup).
PAGE_ALIASES = "page_aliases"


def without_nul(value: Any) -> Any:
    """``value`` with every NUL character removed from its strings (nested lists / dicts too). Sites
    send them now and then; PostgreSQL refuses a NUL in text, so one would cost the whole event.
    Allocation-free in the usual case: a value without NUL comes back as the very same object."""
    if isinstance(value, str):
        return value.replace("\x00", "") if "\x00" in value else value
    if isinstance(value, dict):
        items = [(without_nul(k), without_nul(v)) for k, v in value.items()]
        return value if all(a is k and b is v for (a, b), (k, v) in zip(items, value.items(), strict=True)) else dict(items)
    if isinstance(value, list | tuple):
        clean = [without_nul(v) for v in value]
        return value if all(a is b for a, b in zip(clean, value, strict=True)) else type(value)(clean)
    return value


class TierStatus(StrEnum):
    ON_SALE = "on_sale"
    SOLD_OUT = "sold_out"
    COMING_SOON = "coming_soon"
    CLOSED = "closed"


class TicketKind(StrEnum):
    FREE = "free"
    PAID = "paid"
    UNKNOWN = "unknown"


class EntryType(StrEnum):
    FREE = "free"
    PAID = "paid"
    FREE_AND_PAID = "free_and_paid"
    UNKNOWN = "unknown"


_CURRENCY_SIGNS = {"$": "USD", "₪": "ILS", "NIS": "ILS", "€": "EUR", "£": "GBP"}


def _iso_currency(value: Any) -> Any:
    """Every source alike: the ISO code the site formats prices with. OGO wrote "$" (a Dubai show, 2026-11-12)
    and the browser's Intl.NumberFormat threw on it."""
    if isinstance(value, str):
        code = value.strip()
        return _CURRENCY_SIGNS.get(code.upper(), code.upper())
    return value


Currency = Annotated[str, BeforeValidator(_iso_currency)]


class TicketTier(BaseModel):
    source_ticket_id: str | None = None
    name: str
    description: TidyText = None
    # Face value of the current round.
    price: Decimal | None = None
    original_price: Decimal | None = None
    # Online booking fee charged on top of ``price`` (None when unknown/included).
    service_fee: Decimal | None = None
    # Every price round of this tier in order (e.g. free until 23:30, then 80).
    price_rounds: list[float] = Field(default_factory=list)
    currency: Currency = "ILS"
    # Number of people admitted by one ticket (e.g. 2 for a couple ticket).
    admits: int = 1
    is_free: bool = False
    # Registration ticket whose price is paid at the venue (cash / box office).
    pay_at_door: bool = False
    is_sold_out: bool = False
    is_active: bool = True
    status: TierStatus = TierStatus.ON_SALE
    remaining: int | None = None
    sale_start: datetime | None = None
    sale_end: datetime | None = None

    @model_validator(mode="before")
    @classmethod
    def _no_nul(cls, data: Any) -> Any:
        return without_nul(data)

    @model_validator(mode="after")
    def _derive_status(self) -> TicketTier:
        """Keep the boolean flags and ``status`` consistent whichever one a scraper set."""
        if self.status is TierStatus.ON_SALE:
            if self.is_sold_out:
                self.status = TierStatus.SOLD_OUT
            elif not self.is_active:
                self.status = TierStatus.CLOSED
        self.is_sold_out = self.status is TierStatus.SOLD_OUT
        self.is_active = self.status is TierStatus.ON_SALE
        return self

    @computed_field
    @property
    def kind(self) -> TicketKind:
        if self.pay_at_door:
            return TicketKind.PAID
        if self.is_free or self.price == 0:
            return TicketKind.FREE
        return TicketKind.PAID if self.price is not None else TicketKind.UNKNOWN

    @computed_field
    @property
    def total_price(self) -> Decimal | None:
        """What the buyer pays: face value plus the online booking fee."""
        if self.price is None:
            return None
        return self.price + (self.service_fee or 0)


def _has_name(text: str | None) -> bool:
    """A letter or digit in any script: "@", "!" or "" is no name."""
    return any(ch.isalnum() for ch in text or "")


class ScrapedEvent(BaseModel):
    source: str
    source_event_id: str
    url: HttpUrl
    title: TitleText
    description: TidyText = None
    start_at: datetime | None = None
    end_at: datetime | None = None
    # False when the source gave no end and enrichment set one (Enricher._fill_end): never shown as an hour.
    end_known: bool = True
    # False when the source gives a date without a time (start_at is then that day's midnight).
    time_known: bool = True
    venue_name: str | None = None
    address: str | None = None
    city: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    # ISO country code of an event abroad (None = Israel); abroad events have their own section.
    country: str | None = None
    # Genres as reported by the source (normalized later by enrichment).
    source_genres: list[str] = Field(default_factory=list)
    event_types: list[str] = Field(default_factory=list)
    # Performers / DJs exactly as the source lists them.
    artists: list[str] = Field(default_factory=list)
    # Links / photo the source gives for those artists; saved to the artist book, not the event.
    artist_profiles: list[ArtistProfile] = Field(default_factory=list)
    min_age: int | None = None
    organizer: str | None = None
    # Primary artwork plus every other image the source exposes (flyers, banners, gallery).
    image_url: str | None = None
    images: list[str] = Field(default_factory=list)
    currency: Currency = "ILS"
    min_price: Decimal | None = None
    max_price: Decimal | None = None
    is_sold_out: bool = False
    tickets: list[TicketTier] = Field(default_factory=list)
    # Source-specific parameters that have no dedicated column.
    extra: dict[str, Any] = Field(default_factory=dict)

    # Filled by enrichment.
    slug: str | None = None
    venue_slug: str | None = None
    genres: list[str] = Field(default_factory=list)
    lineup: list[str] = Field(default_factory=list)
    has_free_entry: bool = False
    # Latest sale end among the free tiers still on sale (None = no known end).
    free_entry_until: datetime | None = None
    # Had a free tier that is gone (sold out / closed) while paid tickets remain.
    free_sold_out: bool = False
    # A ticket sells below its original price, or the text offers a discount code.
    has_discount: bool = False
    entry_type: EntryType = EntryType.UNKNOWN
    in_target_city: bool | None = None
    # IANA zone of a venue abroad (None = Israel's): its times are shown in the venue's local time.
    time_zone: str | None = None
    local_date: date | None = None
    day_of_week: str | None = None
    time_slot: str | None = None
    is_weekend: bool | None = None
    area: str | None = None

    @model_validator(mode="before")
    @classmethod
    def _no_nul(cls, data: Any) -> Any:
        return without_nul(data)

    @field_validator("start_at", "end_at")
    @classmethod
    def _require_tz(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.tzinfo is None:
            raise ValueError("event datetimes must be timezone-aware")
        return value

    @field_validator("min_age")
    @classmethod
    def _age_limit_or_none(cls, value: int | None) -> int | None:
        # Box offices write 0 or 1 for "no age limit" (Eventer's ageLimit, GO-OUT's MinimumAge): shown as "מגיל 1" on
        # 6,160 coming events, JustLoveIt's grades 10-12 party among them (22.12.2026).
        return value if value is not None and value > 1 else None

    @model_validator(mode="after")
    def _end_after_start(self) -> ScrapedEvent:
        """An end before the start is a time on the start's calendar day (Zygo, 22:00 to 02:00): the next day's
        when that keeps the event under a day, else unknown. An end at the start is no end: unknown, never the
        same hour a day later (10.12.2026: 845 listings ran exactly 24 hours, a Dudu Tassa concert, stand-up,
        children's shows "on now" the next morning; HappyTLV writes endDate = startDate for every show). An unknown
        end is never kept past the start's calendar day (retention.is_current: gone at midnight)."""
        if self.start_at and self.end_at and self.end_at <= self.start_at:
            next_day = self.end_at + timedelta(days=1)
            self.end_at = next_day if self.start_at < next_day < self.start_at + timedelta(days=1) else None
        return self

    @model_validator(mode="after")
    def _named(self) -> ScrapedEvent:
        """A title with no letter or digit gets a name: the lineup, the organizer (once: GO-OUT's "Justhat
        Justhat"), or the description's first line. GO-OUT's Justhat night on 4.12.2026 had no title at all and
        led the "טכנו" search as an empty card; Dice / Eventbrite / Posh had "@", '"', "!", "." (every source:
        one check here)."""
        if _has_name(self.title):
            return self
        organizer = " ".join(dict.fromkeys((self.organizer or "").split()))
        first_line = next((ln.strip() for ln in (self.description or "").splitlines() if _has_name(ln)), "")
        for name in (" · ".join(self.artists[:3]), organizer, first_line[:80]):
            if _has_name(name):
                self.title = name.strip()
                break
        return self

    @model_validator(mode="after")
    def _merge_artwork(self) -> ScrapedEvent:
        """``images`` always starts with the primary artwork and holds no duplicates, and no site logo /
        favicon / placeholder (every source: one check here, not one per scraper)."""
        self.images = list(dict.fromkeys(i for i in [self.image_url, *self.images] if i and not is_site_logo(i)))
        self.image_url = self.images[0] if self.images else None
        return self

    @property
    def event_id(self) -> str:
        return f"{self.source}:{self.source_event_id}"
