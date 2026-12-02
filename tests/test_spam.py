"""Spam posing as events is dropped (partylinks.spam): posh listed 130 airline "offices" with a phone number
as events on 1.12.2026. Real titles with a phone number or a service word stay."""

from __future__ import annotations

import pytest

from partylinks.config import get_settings
from partylinks.spam import is_spam


@pytest.mark.parametrize(
    ("title", "description", "city"),
    [
        ("📞✈️ +1↣844↣523↣8011 🌍 American Airlines Denver Office 🏢", "assists passengers with reservations", None),
        ("📞✈️ +1↠888↠485↠3085 🌍 British Airways Dubai Office 🏢", "", None),
        ("📞✈️ +1↣844↣523↣8011 🌍 American Airlines JFK Terminal 🏢", "", None),
        ("+61 1800-531-582 New Houses for Sale Forest Lake", "", None),
        ("1-888-485-3085 Qatar Airways Vienna Office", "", None),
        ("+61 1800-531-582 Agents in Forest Lake", "a property manager for investment owners", None),
        ("+61 1800-531-582 Property Management Enquiry Forest Lake", "", None),
        ("+61 1800-531-582 Rental Management Contact Forest Lake", "helps landlords", None),
    ],
)
def test_a_phone_line_posing_as_an_event_is_spam(title: str, description: str, city: str | None) -> None:
    assert is_spam(get_settings().enrichment.spam, title, description, city)


@pytest.mark.parametrize(
    ("title", "description", "city"),
    [
        # A phone number but no service word: a party's table line.
        ('Steak Night Thursday at PROSPECT TEXT "STEAK" to 832.752.2196 for tables', "", None),
        # A city: a real event, whatever its words.
        ("Call 1-800-555-0199 for reservations: New Year's Eve Gala", "reservations at the office", "Houston"),
        # Times are no phone number.
        ("Speeddate Café 14:00 - 15.00 en 16:00 - 17:00 2026", "reservations", None),
        # A service word but no phone number.
        ("Maraboutage Airlines Vol.11 @ Unité22", "", None),
        ("Lambrini Girls: 'No Refunds' Album Release Show", "", None),
    ],
)
def test_real_titles_stay(title: str, description: str, city: str | None) -> None:
    assert not is_spam(get_settings().enrichment.spam, title, description, city)


def test_switched_off_drops_nothing() -> None:
    spam = get_settings().enrichment.spam.model_copy(update={"enabled": False})
    assert not is_spam(spam, "📞✈️ +1↣844↣523↣8011 🌍 American Airlines Denver Office 🏢", "", None)


def test_the_enricher_drops_it_before_anything_else() -> None:
    from datetime import UTC, datetime, timedelta

    from partylinks.enrichment import Enricher
    from partylinks.models import ScrapedEvent

    event = ScrapedEvent(
        source="posh", source_event_id="6b0e6a651f1c3b76ea88c6a0", url="https://posh.vip/e/x",
        title="📞✈️ +1↣844↣523↣8011 🌍 American Airlines Denver Office 🏢", venue_name="United States",
        start_at=datetime.now(UTC) + timedelta(days=3),
        description="The American Airlines Denver Office assists passengers with flight reservations, refunds.",
    )  # fmt: skip
    assert Enricher(get_settings().enrichment, get_settings().timezone).enrich(event) is None
