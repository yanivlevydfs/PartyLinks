""""Who's coming with me?": a group plan for one event, shared in WhatsApp.

WhatsApp gives a web page no way to open a group or a poll, so the poll is ours: a short link
(``/plan/<id>``) the friends open from the chat and answer with a name only (I'm in / maybe / not
this time), no sign-up. Each browser keeps a random voter key (localStorage) to change its own
answer; the key is never shown to anyone else. The key travels in the ``X-Plan-Voter``
header, never in a URL.

Signed in, a plan is also a group in the account ("my groups", ``/groups``): its creator (``owner_id``)
names, renames or deletes it, and a friend who answers signed in (``plan_votes.user_id``) sees it there
and changes the answer from any device; only that account can. It still goes with its event. Account
links are made only on writes from our own pages (``X-Requested-With``), never by a cross-site post.

The creator also cleans and decides: removes an answer (spam) or an added event, and sets "we're going to X"
with a meeting time and place. A friend may add a short note beside the answer.

One file per concern:
- ``models``: the ``plans``, ``plan_votes`` and ``plan_events`` tables, on the app's one ``Base`` (``partylinks.db``
  imports them, so ``create_schema`` sees them).
- ``schemas``: what the endpoints take and give.
- ``service``: the shared logic (a plan's live events, the plan as the page sees it, who writes, who owns).
- ``routes``: ``POST /plans``, ``GET /plans/{id}``, ``POST /plans/{id}/votes`` (public writes, each with its own
  per-IP limit), ``PATCH /plans/{id}`` (rename), ``POST`` / ``DELETE /plans/{id}/events`` (an event of the same
  day; the creator removes one), ``DELETE /plans/{id}/votes/{n}`` and ``PUT`` / ``DELETE /plans/{id}/decision``
  (the creator).
- ``groups``: ``/api/me/groups`` (list, leave / delete).
- ``cleanup``: ``delete_plans`` (called by ``db.delete_events``: no plan outlives its event) and ``forget_user``
  (called by ``accounts.service.delete_user``).
- ``preview``: the server-rendered ``/plan/{id}`` that WhatsApp's link preview reads (never indexed).

Hooks into the rest of the app, one line each: ``db`` imports ``models`` and calls ``cleanup.delete_plans``,
``api`` includes ``routes.router``, ``seo.register`` calls ``preview.register_page``, ``delete_user`` calls
``cleanup.forget_user``. Push notifications about plans (friends' answers, a reminder to the "maybe"s) are in
``partylinks.notifications``.
"""
