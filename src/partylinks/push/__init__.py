"""Web push notifications (the owner, 3.12.2026): a signed-in user's alert matches on their phone and computer.

Standard Web Push (RFC 8030 / 8291 / 8292): the browser subscribes with the site's VAPID public key and gives an
endpoint at its push service (Google's for Chrome / Edge / Android, Mozilla's, Apple's); the server encrypts a
small JSON payload for that browser and POSTs it there; ``web/public/sw.js`` shows it and opens its link on a tap.
No app, no Firebase project, no cost. iPhone: only a site added to the home screen (iOS 16.4+).

- ``models``: ``push_subscriptions``, one row per browser of a user.
- ``routes``: ``/api/me/push`` (key, subscribe, unsubscribe one or all, a test notification).
- ``send``: payload encryption (``http_ece``, aes128gcm) and the VAPID header (``py_vapid``), sent with httpx.
- ``jobs``: after each alert matcher pass, one notification per user with the pass's new matches.

No daily cap (the owner's call): a user turns off an alert's push, or every push, on /alerts; the browser's own
permission switch works too (the push service then answers 404 / 410 and the subscription is deleted).
"""
