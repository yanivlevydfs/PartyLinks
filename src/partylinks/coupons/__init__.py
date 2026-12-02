"""Community coupons: discount codes visitors share for an event's tickets at one store (docs/coupons.md).

We don't know the sellers' codes; the crowd does. Anyone (no sign-in needed) adds a code for one listing (a store's page
of an event), everyone sees it on the event page and a "coupon" tag on its card, and the crowd's
"worked / didn't work" votes keep the list honest (codes that keep failing hide themselves).

- ``config``: ``coupons:`` in settings.yaml.
- ``models``: ``event_coupons`` (key: store, listing, code) and ``coupon_votes``, on the app's one ``Base``;
  the clean-up hook ``delete_coupons`` (called by ``db.delete_events``).
- ``rules``: code / note normalising and checks, the vote score and when a coupon hides.
- ``filters``: ``has_coupon``, the events list's "has a coupon" filter (``?coupon=true``).
- ``routes``: the event's coupons, add, vote, the user's own list and removal, the admin's removal,
  and ``group_counts`` for the cards' tag.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from fastapi import FastAPI


def install(app: FastAPI) -> None:
    """The coupon routes (the public ones and the admin's removal): the app's only wiring of this package."""
    from partylinks.coupons.routes import admin_router, router  # local: routes imports api's neighbours

    app.include_router(router)
    app.include_router(admin_router)
