"""Push notifications other than alert matches (those are partylinks.push.jobs), each kind in its own module:

- ``reminders``: a saved event (the heart) is near: ``notifications.reminder_hours`` (24 h, 2 h) before it starts.
- ``prices``: a saved event got cheaper, by at least ``notifications.min_drop_percent``.
- ``answers``: friends answered a "who's coming?" plan the user made.
- ``maybes``: a friend answered "maybe" to a plan (signed in): a nudge a day before the event.
- ``prefs``: the user's switch for each kind (/api/me/notifications); all on until turned off.

They go to every browser the user turned push on in (partylinks.push: subscriptions, encryption, VAPID), from
one job (``jobs``, every ``notifications.interval_minutes``). Each one is marked in ``notifications_sent`` before
it goes: at most once. No daily cap (the owner, 3.12.2026: a user turns a kind, or push, off). Nothing goes in a
day of mourning's hours (partylinks.mourning.quiet)."""
