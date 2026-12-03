"""New events x active alerts -> ``alert_hits``. Matching is ``build_event_filters`` itself, so an alert
finds exactly what the same filters show on the site.

One query per alert was 330 s a pass at production size (31k distinct searches x 500 new events), so a
pass asks the database once per *single filter value* instead (each genre, region, area, time slot, word,
date window: a few hundred small queries over the new events) and combines those sets per alert. That is
the same answer: ``build_event_filters`` ANDs one clause per filter, and every list filter is any-of its
values, so an alert's events are the intersection over its filters of the union over each list's values.
The one clause that depends on another filter, "Israel only unless searching" (``abroad``), is the base set.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, cast
from zoneinfo import ZoneInfo

from sqlalchemy import delete, exists, func, select, text, update
from sqlalchemy.orm import Session, aliased

from partylinks.accounts.models import UserRow
from partylinks.alerts import held
from partylinks.alerts.criteria import Criteria
from partylinks.alerts.models import AlertHitRow, AlertRow, AlertStateRow
from partylinks.config import Settings
from partylinks.db import Database, EventRow, upcoming_filter, utcnow

if TYPE_CHECKING:
    from sqlalchemy.engine import CursorResult

log = logging.getLogger(__name__)
# An event is matched once it is this old: by then its run has committed (first_seen_at is stamped before the
# commit), duplicates are regrouped and places geocoded (area / region filters need them).
# ponytail: a fixed wait; a "post-steps done" mark per run would allow less, if 30 minutes ever matters.
SETTLE = timedelta(minutes=30)
# Until 8d588e9 (deployed by then) one click on the quiz, or a sign-in URL from history, saved an alert nobody
# asked for. Those are switched off once (not deleted): any edit before RETIRED_AT (toggling them at /alerts
# while they flooded the bell) still counts as unasked; one switched back on after it is left alone.
# Aware datetimes: UTCDateTime reads a naive one as the server's local time (Israel), 2-3 hours off.
UNASKED_BEFORE = datetime(2026, 10, 30, 9, 45, tzinfo=UTC)
RETIRED_AT = datetime(2026, 10, 31, 1, 30, tzinfo=UTC)  # after this fix is deployed
LISTS = ("genre", "region", "area", "time_slot")  # any-of: the union of each value's events
WHEN = ("weekend", "date_from", "date_to")  # one window together


class _Sets:
    """Which of the new events each single filter value lets through, each asked once per pass."""

    def __init__(self, settings: Settings, session: Session, new_ids: list[str]) -> None:
        from partylinks.api import build_event_filters  # local: api imports the alert routes

        self.build, self.settings, self.session, self.new_ids = build_event_filters, settings, session, new_ids
        self.cache: dict[tuple[Any, ...], frozenset[str]] = {}
        self.queries = 0

    def ids(self, **params: Any) -> frozenset[str]:
        key = tuple(sorted((k, tuple(v) if isinstance(v, list) else v) for k, v in params.items()))
        if key not in self.cache:
            clauses = self.build(self.settings, **params)
            query = select(EventRow.id).where(EventRow.id.in_(self.new_ids), *clauses)
            self.cache[key] = frozenset(self.session.scalars(query))
            self.queries += 1
        return self.cache[key]

    def match(self, params: dict[str, Any]) -> frozenset[str]:
        """What ``build_event_filters(**params)`` returns among the new events."""
        # The base: Israel only, unless the alert searches a word (then everywhere, as the site does).
        found = self.ids(q=params["q"]) if "q" in params else self.ids()
        for key in LISTS:
            if values := params.get(key):
                found &= frozenset().union(*(self.ids(anywhere=True, **{key: [v]}) for v in values))
        for key in ("city", "free_entry", "discount", "min_price", "max_price"):
            if key in params:
                found &= self.ids(anywhere=True, **{key: params[key]})
        if window := {k: params[k] for k in WHEN if k in params}:
            found &= self.ids(anywhere=True, **window)
        return found


def _insert_hits(session: Session, rows: list[tuple[int, str, str, datetime]]) -> None:
    """COPY into a temporary table, then one INSERT ... ON CONFLICT DO NOTHING: a multi-row INSERT built
    by SQLAlchemy took 140 of 190 s for 800k matches."""
    if not rows:
        return
    session.execute(text(
        "CREATE TEMP TABLE new_hits (alert_id int, event_id text, user_id varchar(32), matched_at timestamp) ON COMMIT DROP"
    ))  # fmt: skip
    cursor = session.connection().connection.dbapi_connection.cursor()  # type: ignore[union-attr]
    with cursor.copy("COPY new_hits (alert_id, event_id, user_id, matched_at) FROM STDIN") as copy:
        for row in rows:
            copy.write_row(row)
    session.execute(text(
        "INSERT INTO alert_hits (alert_id, event_id, user_id, matched_at) "
        "SELECT alert_id, event_id, user_id, matched_at FROM new_hits ON CONFLICT DO NOTHING"
    ))  # fmt: skip


def prune_ended(db: Database) -> int:
    """Matches of events that are over leave the table, not only when retention deletes the event. Not before a day:
    the daily cap counts the matches of the last 24 hours, and a party matched at 20:00 and over at 03:00 freed its
    slot when deleted, so a user got more than max_hits_per_day (1.12.2026). Every reader of the table (the bell, For
    you, the emails) shows live events only, so a kept ended match is never shown."""
    with db.session() as session:
        ended = delete(AlertHitRow).where(
            AlertHitRow.event_id.not_in(select(EventRow.id).where(upcoming_filter())),
            AlertHitRow.matched_at < utcnow() - timedelta(days=1),
        )
        return cast("CursorResult[Any]", session.execute(ended)).rowcount or 0


def retire_unasked(db: Database) -> int:
    """Switches off the alerts saved by the old one-click button and clears their notifications."""
    with db.session() as session:
        ids = list(session.scalars(
            update(AlertRow)
            .where(AlertRow.active.is_(True), AlertRow.created_at < UNASKED_BEFORE, AlertRow.updated_at < RETIRED_AT)
            .values(active=False).returning(AlertRow.id)
        ))  # fmt: skip
        if ids:
            session.execute(
                update(AlertHitRow).where(AlertHitRow.alert_id.in_(ids), AlertHitRow.cleared_at.is_(None)).values(cleared_at=utcnow())
            )  # fmt: skip
            log.warning("alerts: switched off %d alerts saved before the confirm step", len(ids))
        return len(ids)


def new_event_ids(session: Session, since: datetime, upto: datetime) -> list[str]:
    """The upcoming events that are news in (since, upto]: the site's alerts and the bot's (partylinks.bot)."""
    # New = a group whose first listing was first seen in this window (a second listing of a party
    # already announced is not news), shown by its primary listing.
    group = func.coalesce(EventRow.group_id, EventRow.id)
    # Its own query, not a subquery: inside one, Postgres guessed one row for the outer side and re-ran
    # this GROUP BY for every upcoming event (105 s a pass at 80k events, measured 2026-11-04).
    new_groups = session.scalars(
        select(group).group_by(group)
        .having(func.min(EventRow.first_seen_at) > since, func.min(EventRow.first_seen_at) <= upto)
    ).all()  # fmt: skip
    if not new_groups:
        return []
    # A show the source already listed before this window is not news, at any date: a re-listing under
    # a new id, or one more date of it (a daily tour adds a slot every day, a play adds shows). Without
    # this, those dates came back to the bell every pass, even after the user cleared them.
    older = aliased(EventRow)
    relisted = exists().where(
        older.source == EventRow.source, older.title == EventRow.title,
        older.id != EventRow.id, older.first_seen_at <= since,
    )  # fmt: skip
    return list(session.scalars(
        select(EventRow.id).where(group.in_(new_groups), EventRow.is_primary.is_(True), upcoming_filter(), ~relisted)
    ))  # fmt: skip


def run(settings: Settings, db: Database) -> int:
    """One pass over the events first seen since the last one. Returns the number of new hits."""
    retire_unasked(db)
    prune_ended(db)
    now = utcnow()
    upto = now - SETTLE
    today = datetime.now(ZoneInfo(settings.timezone)).date()
    with db.session() as session:
        state = session.get(AlertStateRow, 1)
        if state is None:  # the first pass starts now: no flood of events that were already there
            session.add(AlertStateRow(id=1, cursor=upto))
            return 0
        new_ids = new_event_ids(session, state.cursor, upto)
        state.cursor = upto
        hold = settings.accounts.hold_over_cap
        if hold:
            held.prune(session)
        per_user: dict[str, dict[str, list[int]]] = defaultdict(lambda: defaultdict(list))  # user -> event -> alerts
        queries = alerts_n = owners_n = 0
        if new_ids:
            # Which sources the new events come from: a source flooding "new" events every pass shows here.
            by_source = session.execute(
                select(EventRow.source, func.count()).where(EventRow.id.in_(new_ids))
                .group_by(EventRow.source).order_by(func.count().desc()).limit(8)
            ).all()  # fmt: skip
            log.debug("alerts: new events by source: %s", ", ".join(f"{src} {n}" for src, n in by_source))
            alerts = session.execute(
                select(AlertRow.id, AlertRow.user_id, AlertRow.criteria, AlertRow.criteria_hash)
                .join(UserRow, UserRow.id == AlertRow.user_id)
                .where(AlertRow.active.is_(True), UserRow.blocked_at.is_(None))
            ).all()
            owners: dict[str, list[tuple[int, str]]] = defaultdict(list)
            criteria: dict[str, Criteria] = {}
            for alert_id, user_id, raw, digest in alerts:
                owners[digest].append((alert_id, user_id))
                criteria.setdefault(digest, Criteria.model_validate(raw))
            sets = _Sets(settings, session, new_ids)
            for digest, who in owners.items():
                for event_id in sets.match(criteria[digest].params(today)):
                    for a, u in who:
                        per_user[u][event_id].append(a)
            queries, alerts_n, owners_n = sets.queries, len(alerts), len(owners)
        # Matches that waited for room (over the daily cap in an earlier pass) compete with the new ones.
        waiting = held.waiting(session) if hold else {}
        for u, events in waiting.items():
            for e, ids in events.items():
                per_user[u][e] = sorted(set(per_user[u][e]) | set(ids))
        if not per_user:
            return 0
        stamp = now.replace(tzinfo=None)  # UTCDateTime columns hold naive UTC
        info = session.execute(
            select(EventRow.id, EventRow.start_at, EventRow.title).where(
                EventRow.id.in_({e for events in per_user.values() for e in events})
            )
        ).all()
        starts = {i: s for i, s, _ in info}
        titles = {i: t for i, _, t in info}
        # A new show listed at many dates is one notification, its soonest date. Flood guard when set (0 = none, the
        # owner since 3.12.2026): one pass gives a user at most max_hits_per_pass new events, the soonest, and no more
        # than max_hits_per_day in 24 hours.
        day = session.execute(
            select(AlertHitRow.user_id, func.count(AlertHitRow.event_id.distinct()))
            .where(AlertHitRow.user_id.in_(list(per_user)), AlertHitRow.matched_at >= now - timedelta(days=1))
            .group_by(AlertHitRow.user_id)
        ).all()  # fmt: skip
        had = dict(day)
        rows: list[tuple[int, str, str, datetime]] = []
        over: list[tuple[int, str, str]] = []
        per_pass, per_day = settings.accounts.max_hits_per_pass, settings.accounts.max_hits_per_day
        for u, events in per_user.items():
            shows: dict[str, str] = {}
            for e in sorted(events, key=lambda e: (starts.get(e) is None, starts.get(e) or now, e)):
                if e in starts:  # an event deleted since it was held is gone
                    shows.setdefault(titles.get(e) or e, e)
            ordered = list(shows.values())
            caps = ([per_pass] if per_pass else []) + ([per_day - had.get(u, 0)] if per_day else [])
            cap = min(caps) if caps else len(ordered)
            soonest, rest = ordered[: max(cap, 0)], ordered[max(cap, 0) :]
            rows += [(a, e, u, stamp) for e in soonest for a in events[e]]
            over += [(a, e, u) for e in rest for a in events[e]]
            released = sum(1 for e in soonest if e in waiting.get(u, {}))
            if released:
                log.info("alerts: user %s got %d waiting matches now that the day's cap has room", u, released)
            if rest:
                log.warning(
                    "alerts: user %s had %d new matches in one pass, kept the soonest %d, %s %d (cap: %d a pass, %d a "
                    "day, %d already in the last 24 h)",
                    u, len(ordered), len(soonest), "held" if hold else "dropped", len(rest),
                    settings.accounts.max_hits_per_pass, settings.accounts.max_hits_per_day, had.get(u, 0),
                )  # fmt: skip
        _insert_hits(session, rows)
        if hold:
            kept = held.replace(session, list(per_user), over, stamp, settings.accounts.max_held_per_user)
            if kept:
                log.info("alerts: %d matches wait for room under the daily cap", kept)
    log.info(
        "alerts: %d new events, %d alerts (%d distinct), %d queries, %d hits",
        len(new_ids), alerts_n, owners_n, queries, len(rows),
    )  # fmt: skip
    return len(rows)
