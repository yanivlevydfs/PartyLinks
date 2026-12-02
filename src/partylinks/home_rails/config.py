"""``home_rails:`` in settings.yaml; the admin changes any of it in the config tab (config_overrides)."""

from __future__ import annotations

from datetime import date, timedelta
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from partylinks.holiday_pages.config import HolidaySeason

if TYPE_CHECKING:
    from collections.abc import Mapping

    from partylinks.config import EnrichmentSettings


class HomeRail(BaseModel):
    key: str = Field(min_length=1)  # the web's title is t.rails[key]; a key without one is not shown
    genre: list[str] = Field(default_factory=list)  # any of these (and their sub-genres)
    exclude: list[str] = Field(default_factory=list)  # none of these (and their sub-genres)
    days: int = Field(30, ge=1, le=365)  # from now to this many days ahead
    multi: bool = False  # only events on more than one ticket site
    today: bool = False  # only today's
    time_slot: list[str] = Field(default_factory=list)  # enrichment.time_slots keys
    free_entry: bool = False  # only events with a free tier
    weekend: bool = False  # only weekend days (enrichment.weekend_days)
    abroad: bool = False  # events abroad instead of in Israel
    discount: bool = False  # only events with a discount on some ticket site
    max_price: float | None = Field(None, gt=0)  # cheapest ticket at most this much (free ones excluded)
    # Only the next dates of this holiday (a holiday_pages.names key: purim, new_year...), however far; `days` is ignored.
    holiday: str | None = None
    # Its banner: a drawn picture (holiday_pages.art's names, web/public/holidays/<art>.webp); none: plain.
    art: str | None = None
    # Only the next such calendar month (6: June, this one's rest while in it), however far; `days` is ignored.
    month: int | None = Field(None, ge=1, le=12)
    # The cards' order: "trending" (on the most ticket sites first), "latest" (the latest to end first: the
    # end time, else the start plus retention.assumed_duration_hours; a place's closing hour) or "rating" (a
    # place's Google rating, the best first).
    sort: Literal["trending", "latest", "rating"] = "trending"
    # Places (bars, cafés, attractions: one listing per day they open, partylinks.placecards) only, or events only.
    places: bool | None = None
    region: list[str] = Field(default_factory=list)  # enrichment.regions keys (jerusalem, haifa, galilee, negev...)
    day_of_week: list[str] = Field(default_factory=list)  # "thursday", "friday"...: only those days
    min_age: int | None = Field(None, ge=1, le=99)  # a door policy of at least this age (events' min_age)
    # A place's own amenities ("כלבים מותרים", "מתאים לילדים") and tags ("דייט", "קוקטיילים"): any of them.
    amenity: list[str] = Field(default_factory=list)
    place_tag: list[str] = Field(default_factory=list)
    min_reviews: int | None = Field(None, ge=1)  # a place's Google reviews, at least
    min_price_level: int | None = Field(None, ge=1, le=4)  # a place's ₪ to ₪₪₪₪ as 1-4
    max_price_level: int | None = Field(None, ge=1, le=4)
    # New films (home_rails.films): films released in Israel in the last this many days, one card per film, the
    # newest release first. Cinema only (`genre` is ignored; `exclude` still applies), and the one row
    # exclude_genres does not empty.
    new_films: int | None = Field(None, ge=1, le=120)
    # With new_films: kids' and family films only (partylinks.films.kids).
    kids_films: bool = False
    # Its themes on the home page's row filter (home_rails.themes keys): these only, instead of the ones its
    # genres and settings give it (a row of many genres, "tonight", is not every genre's theme).
    theme: list[str] = Field(default_factory=list)

    def cache_tag(self, today: date) -> str:
        """Its settings, and the day for a row whose dates move with it: either changing rebuilds it at once."""
        daily = self.today or self.weekend or self.holiday or self.month or self.new_films
        return self.model_dump_json() + (today.isoformat() if daily else "")

    def window(self, today: date, seasons: Mapping[str, HolidaySeason] | None = None) -> tuple[date, date] | None:
        """The row's own dates (its holiday's or month's next ones), or None: from now to `days` ahead.
        ``seasons``: holiday_pages.seasons (a season holiday's own days)."""
        from partylinks.search import _next_holiday, _next_month

        if self.holiday:  # no known dates left: an empty window (the row hides)
            span = _next_holiday(today, self.holiday, seasons)
            return span or (today - timedelta(days=1), today - timedelta(days=1))
        return _next_month(today, self.month) if self.month else None


# A row's settings that put it in a theme (RailTheme.flags): any of them set.
RowFlag = Literal[
    "today", "weekend", "day_of_week", "time_slot", "free_entry", "max_price", "discount", "region", "abroad",
    "holiday", "month", "places", "new_films", "kids_films", "min_age",
]  # fmt: skip


class RailTheme(BaseModel):
    """A chip of the home page's row filter (web/src/row_filter): the rows it shows, picked by their genres or
    settings, so a new row finds its theme without the web knowing it (partylinks.home_rails.themes)."""

    key: str = Field(min_length=1)
    he: str = Field(min_length=1)
    en: str = Field(min_length=1)
    icon: str = ""
    genre: list[str] = Field(default_factory=list)  # a row with any of these (or their sub-genres)
    flags: list[RowFlag] = Field(default_factory=list)  # a row with any of these settings
    rows: list[str] = Field(default_factory=list)  # these rows too (the smart rows: now, popular, rainy...)
    words: list[str] = Field(default_factory=list)  # more words the row search finds it by (any language)


class HomeRailsSettings(BaseModel):
    # In screen order (the admin's order: the rows in `fixed` keep it, the web shuffles the others).
    rows: list[HomeRail] = Field(default_factory=list)
    # Rows that keep their place in that order (any row key, the smart and holiday rows too). Every other row the
    # web shuffles into the remaining places on each load of the site (the owner's call, 2.12.2026).
    fixed: list[str] = Field(default_factory=lambda: ["trending"])
    # Genres no home row shows, the smart and holiday rows too (and their sub-genres): the owner's rule.
    exclude_genres: list[str] = Field(default_factory=list)
    # Cards per row's pool (the page shows a random dozen of them).
    pool: int = Field(30, ge=3, le=100)
    # Each row's cards are kept this long (home_rails.RowCache), however often the whole response is rebuilt...
    row_ttl_seconds: float = Field(900, ge=0)
    # ...and one rebuild refreshes at most this many stale rows (a row is ~0.5 s of queries on prod).
    rows_per_build: int = Field(10, ge=1)
    # The home page's row filter, in chip order: a row may be in several themes, or in none.
    themes: list[RailTheme] = Field(default_factory=list)

    @field_validator("themes")
    @classmethod
    def _unique_themes(cls, themes: list[RailTheme]) -> list[RailTheme]:
        keys = [t.key for t in themes]
        if dupes := sorted({k for k in keys if keys.count(k) > 1}):
            raise ValueError(f"theme keys used twice: {', '.join(dupes)}")
        return themes

    @model_validator(mode="after")
    def _known_themes(self) -> HomeRailsSettings:
        """A row's theme must be a home_rails.themes key (a typo would drop the row from its chip)."""
        known = {t.key for t in self.themes}
        if unknown := sorted({t for r in self.rows for t in r.theme if t not in known}):
            raise ValueError(f"home_rails.rows[].theme: no such theme {', '.join(unknown)}")
        return self

    @field_validator("rows")
    @classmethod
    def _unique_keys(cls, rows: list[HomeRail]) -> list[HomeRail]:
        keys = [r.key for r in rows]
        if dupes := sorted({k for k in keys if keys.count(k) > 1}):
            raise ValueError(f"row keys used twice: {', '.join(dupes)}")
        return rows

    def unknown_genres(self, enrichment: EnrichmentSettings) -> list[str]:
        """Genre names in the rows that are no genre, family or group (a typo would empty its row)."""
        known = {*enrichment.genres, *enrichment.declared_genres, *enrichment.genre_families, *enrichment.genre_groups}
        named = [g for r in self.rows for g in (*r.genre, *r.exclude)] + self.exclude_genres
        named += [g for t in self.themes for g in t.genre]
        return sorted({g for g in named if g not in known})
