"""Which picture an event shows, everywhere (cards, event page, JSON-LD, mails).

The owner's chain (2026-11-11): the event's own stored picture, else a duplicate listing's stored
picture, else the drawn card. Never the source site's own URL: the browser must not fetch pictures from
other sites (bonire.live answered 404 to visitors, 2026-11-28); until its download lands, the drawn card. A picture that
failed to download (403, 404, "not an image") or a site logo / favicon / placeholder is no picture:
Berry Sakharof's page (tickchak) had none because its only "picture" was ticketmaster's favicon,
though 11 duplicates of it had real ones; 476 events were in the same state.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from partylinks.parsing import is_site_logo

if TYPE_CHECKING:
    from partylinks.db import EventRow, ImageRow


def usable(image: ImageRow) -> bool:
    """Stored on our side; never one still waiting for its download, a failed one or a site logo."""
    return not is_site_logo(image.url) and image.downloaded_at is not None


def live_images(row: EventRow) -> list[ImageRow]:
    return [i for i in row.images if usable(i)]


def live_image_url(row: EventRow) -> str | None:
    """Our stored copy of the event's own picture (``/images/<id>``); none while it is not downloaded,
    when it failed or when it is a logo. Never the source's URL."""
    url = row.image_url
    if not url or is_site_logo(url):
        return None
    return next((f"/images/{i.id}" for i in row.images if i.url == url and i.downloaded_at is not None), None)
