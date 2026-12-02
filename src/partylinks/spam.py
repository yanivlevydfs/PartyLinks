"""Spam posing as events: a phone number for "customer service" listed as an event (posh, 1.12.2026: 130 listings
like "📞✈️ +1↣844↣523↣8011 🌍 American Airlines Denver Office 🏢", venue "United States", no city; airline
"offices", "terminals" and property sales). ``enrichment.spam`` in settings.yaml; Enricher.enrich drops a match.

A listing is spam only when all three hold, so a real party's "text STEAK to 832.752.2196 for tables" stays:
the title holds a phone number (its digits may be split by symbols, never by ":" - a time is no phone),
the title or text names a service (spam.words), and the event has no city."""

from __future__ import annotations

import logging
import re
from functools import cached_property

from pydantic import BaseModel, ConfigDict, Field

log = logging.getLogger(__name__)


class SpamSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    # A phone number: at least this many digits in a row, split only by symbols other than ":" ("+1↣844↣523↣8011").
    min_digits: int = Field(10, ge=7, le=15)
    max_gap: int = Field(3, ge=0, le=5)  # symbols allowed between two digits
    # Words of a service, not of an event (case-insensitive, anywhere in the title or the description).
    words: list[str] = Field(default_factory=list)

    @cached_property
    def phone(self) -> re.Pattern[str]:
        return re.compile(rf"(?:\d[^\w:\n]{{0,{self.max_gap}}}){{{self.min_digits},}}")

    @cached_property
    def service(self) -> re.Pattern[str] | None:
        return re.compile("|".join(re.escape(w) for w in self.words), re.IGNORECASE) if self.words else None


def is_spam(settings: SpamSettings, title: str, description: str | None, city: str | None) -> bool:
    """A phone number in the title, a service named, no city: a phone line posing as an event."""
    if not settings.enabled or city or settings.service is None:
        return False
    if not settings.phone.search(title):
        return False
    hit = settings.service.search(title) or settings.service.search(description or "")
    if hit:
        log.info("spam dropped: %r (phone number, %r, no city)", title[:120], hit.group(0))
    return bool(hit)
