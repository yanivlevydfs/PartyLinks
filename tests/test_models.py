from datetime import UTC, datetime

from partylinks.models import ScrapedEvent, TicketTier


def test_every_currency_is_stored_as_an_iso_code() -> None:
    """OGO wrote "$" (2026-11-12) and the site's Intl.NumberFormat crashed the page."""
    codes = {raw: TicketTier(name="x", currency=raw).currency for raw in ("$", "usd", "₪", " eur ", "NIS", "ILS")}
    assert codes == {"$": "USD", "usd": "USD", "₪": "ILS", " eur ": "EUR", "NIS": "ILS", "ILS": "ILS"}


def test_an_age_limit_of_0_or_1_is_no_limit() -> None:
    # Eventer's ageLimit and GO-OUT's MinimumAge say 1 for "no limit": shown as "מגיל 1" (22.12.2026).
    def age(value: int | None) -> int | None:
        start = datetime(2027, 1, 1, 20, tzinfo=UTC)
        return ScrapedEvent(source="s", source_event_id="1", url="https://x.example/1", title="t", start_at=start, min_age=value).min_age

    assert (age(None), age(0), age(1), age(2), age(18)) == (None, None, None, 2, 18)
