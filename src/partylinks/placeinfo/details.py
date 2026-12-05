"""One place's details, merged. Hours: the place's own site first, then HappyTLV's, then Ontopo's."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from sqlalchemy.orm import Session

from partylinks.db import EventRow
from partylinks.placeinfo.config import PlaceInfoSettings
from partylinks.placeinfo.models import OntopoVenueRow, PlaceInfoRow


def _https(site: str) -> str | None:
    return _web(site if "://" in site else f"https://{site}")


def _web(url: Any) -> str | None:
    """A link for the page only when it is http(s): another site's "javascript:" / "data:" never becomes a
    link of ours (security audit 5.12.2026)."""
    return url if isinstance(url, str) and url.strip().lower().startswith(("http://", "https://")) else None


def place_details(session: Session, row: EventRow, cfg: PlaceInfoSettings, lang: str) -> dict[str, Any]:
    """The place page's data for one listing; keys with nothing to say are left out."""
    extra = row.extra or {}
    info = session.get(PlaceInfoRow, row.url)
    venue = session.get(OntopoVenueRow, info.ontopo_slug) if info and info.ontopo_slug else None
    site = (info.site if info else None) or {}
    hours, hours_from = next(
        ((h, name) for h, name in ((site.get("hours"), "site"), (extra.get("hours"), "happytlv"), (venue and venue.hours, "ontopo")) if h),
        (None, None),
    )
    links: list[str] = [u for u in (*(extra.get("links") or []), extra.get("website")) if isinstance(u, str) and _web(u)]
    own_site = next((u for u in links if not any(h in urlsplit(u).netloc for h in cfg.social_hosts)), None)
    found = {
        "hours": hours,
        "hours_from": hours_from,
        "deal_hours": extra.get("deal_hours"),
        "deal_note": extra.get("deal_note"),
        "phone": extra.get("phone") or site.get("phone") or (venue and venue.phone),
        "address": row.address or site.get("address") or (venue and venue.address),
        "website": own_site or (_https(venue.website) if venue and venue.website else None),
        "instagram": next((u for u in links if "instagram.com" in u), None),
        "rating": extra.get("rating"),
        "reviews": extra.get("reviews"),
        "price_level": extra.get("price_level"),
        "maps_url": _web(extra.get("maps_url")),
        "menu_url": _web(extra.get("menu_url")),
        "hood": extra.get("hood"),
        "cuisine": extra.get("cuisine") or (venue and venue.tags),
        "amenities": extra.get("amenities"),
        "tags": [t for t in extra.get("tags") or [] if t in cfg.tags],
        "ontopo_url": cfg.ontopo_booking.format(lang=lang, slug=venue.slug) if venue else None,
        "booking_url": _web(extra.get("booking_url")),
        "faq": extra.get("faq"),  # the source page's own questions and answers (HappyTLV)
    }
    return {k: v for k, v in found.items() if v}
