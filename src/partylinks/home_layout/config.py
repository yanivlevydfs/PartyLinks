"""``home_layout:`` in settings.yaml: the home page's sections, their rows, the "more" thresholds and the context
rules (docs/home-personalization.md §4.1). The admin changes any of it in the config tab (config_overrides)."""

from __future__ import annotations

from typing import Self

from pydantic import BaseModel, Field, field_validator, model_validator

# The days a context rule may name (as home_rails rows' day_of_week).
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


class LayoutSection(BaseModel):
    key: str = Field(min_length=1)  # unique; its title: he / en below, else the web's i18n (home_layout/i18n.ts)
    rows: list[str] = Field(default_factory=list)  # row keys, the strongest first
    show: int | None = Field(None, ge=1)  # rows before "more rows like these" (None: show_default)
    icon: str = ""  # before its title, on the jump bar and its heading
    he: str | None = None  # its title (decision D2), the i18n's when empty
    en: str | None = None


class ContextRule(BaseModel):
    key: str = Field(min_length=1)
    days: list[str] = Field(default_factory=list)  # monday..sunday; empty: every day
    from_hour: int = Field(ge=0, le=23)  # Israel time (the site's timezone)
    to_hour: int = Field(ge=0, le=24)  # from_hour > to_hour wraps past midnight (21-4: until 04:00 the next day)
    sections: list[str] = Field(default_factory=list)  # moved up, in this order
    rows: list[str] = Field(default_factory=list)  # moved to the top of their own section

    @field_validator("days")
    @classmethod
    def _known_days(cls, days: list[str]) -> list[str]:
        if unknown := [d for d in days if d not in WEEKDAYS]:
            raise ValueError(f"unknown days {', '.join(unknown)} (one of {', '.join(WEEKDAYS)})")
        return days

    @model_validator(mode="after")
    def _hours(self) -> Self:
        if self.from_hour == self.to_hour:
            raise ValueError(f"context rule {self.key}: from_hour equals to_hour (an empty window)")
        return self


class ProfileLimits(BaseModel):
    """The visitor's own profile in the browser (phase 3; not used yet)."""

    max_hidden: int = Field(40, ge=0)
    max_pinned: int = Field(12, ge=0)
    max_counts: int = Field(60, ge=0)  # row + genre counters kept
    max_bytes: int = Field(4096, ge=256)
    click_weight: float = Field(1.0, ge=0)
    quiz_weight: float = Field(3.0, ge=0)
    learn_default: bool = False  # passive click learning off until opted in (decision D1)


class QuizOption(BaseModel):
    """One answer of the "what do you feel like?" card (phase 3; not used yet)."""

    key: str = Field(min_length=1)
    icon: str = ""
    genres: list[str] = Field(default_factory=list)  # genre families it means
    sections: list[str] = Field(default_factory=list)  # sections it moves up


class RowStatsSettings(BaseModel):
    """Anonymous views and clicks per home row and day (partylinks.rail_stats, phase 4)."""

    keep_days: int = Field(400, ge=1)  # rows older than this are deleted with the hourly retention
    view_ratio: float = Field(0.5, gt=0, le=1)  # share of a row on screen that counts as its view
    max_keys: int = Field(150, ge=1, le=1000)  # row keys one visit's report may carry (views and clicks each)
    windows: list[int] = Field(default_factory=lambda: [7, 30])  # the admin's columns, in days
    min_views: int = Field(200, ge=1)  # a row seen at least this often...
    min_ctr: float = Field(0.01, ge=0, le=1)  # ...and clicked less than this share of its views is "weak"

    @field_validator("windows")
    @classmethod
    def _windows(cls, windows: list[int]) -> list[int]:
        if not windows or any(not 1 <= w <= 400 for w in windows):
            raise ValueError("windows: one or more day counts, 1-400")
        return sorted(set(windows))


class HomeLayoutSettings(BaseModel):
    enabled: bool = False  # the rollback switch: off is the flat list of rows
    sections: list[LayoutSection] = Field(default_factory=list)  # in screen order before the context rules
    default_section: str = "more"  # where a row no section names goes (a new smart row, an admin-added row)
    show_default: int = Field(4, ge=1)
    lead_section: str | None = "hot"  # always first (None: none is)
    holiday_first: bool = True  # a holiday near: holiday_section right after lead_section
    holiday_section: str = "holidays"
    region_section: str = "regions"
    region_rows: dict[str, str] = Field(default_factory=dict)  # enrichment.regions key -> its row key
    region_keep_hours: int = Field(24, ge=0, le=24 * 30)  # the visitor's region, kept in the browser this long
    context: list[ContextRule] = Field(default_factory=list)
    profile: ProfileLimits = Field(default_factory=ProfileLimits)
    personal: bool = False  # phase 3 switch
    stats: bool = False  # phase 4 switch: the per-row counters (row_stats)
    row_stats: RowStatsSettings = Field(default_factory=RowStatsSettings)
    taste_quiz: list[QuizOption] = Field(default_factory=list)

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        keys = [s.key for s in self.sections]
        if dupes := sorted({k for k in keys if keys.count(k) > 1}):
            raise ValueError(f"home_layout: sections used twice: {', '.join(dupes)}")
        rows = [r for s in self.sections for r in s.rows]
        if dupes := sorted({r for r in rows if rows.count(r) > 1}):
            raise ValueError(f"home_layout: rows placed twice (one section each): {', '.join(dupes)}")
        if not self.sections:  # nothing to check against (the switch is off, or a test's settings)
            return self
        known = set(keys)
        named = {
            "default_section": [self.default_section],
            "lead_section": [self.lead_section] if self.lead_section else [],
            "holiday_section": [self.holiday_section],
            "region_section": [self.region_section],
            **{f"context {c.key}": c.sections for c in self.context},
            **{f"taste_quiz {q.key}": q.sections for q in self.taste_quiz},
        }
        for where, sections in named.items():
            if unknown := [s for s in sections if s not in known]:
                raise ValueError(f"home_layout {where}: no such section {', '.join(unknown)}")
        rules = [c.key for c in self.context]
        if dupes := sorted({k for k in rules if rules.count(k) > 1}):
            raise ValueError(f"home_layout: context rules used twice: {', '.join(dupes)}")
        return self

    def section_of(self) -> dict[str, str]:
        """{row key: its section key} for every row a section names."""
        return {r: s.key for s in self.sections for r in s.rows}

    def unknown_rows(self, known: set[str]) -> list[str]:
        """Row keys named here that are no row (a warning only: an admin removing a row must not be blocked)."""
        named = {r for s in self.sections for r in s.rows}
        named |= {r for c in self.context for r in c.rows} | set(self.region_rows.values())
        return sorted(named - known)
