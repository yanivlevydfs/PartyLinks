"""⭐ Follow an artist or a venue: an alert that matches the event's own lineup or venue (the artist and
venue pages' match), not the name anywhere in the text. Reached from ⭐ under a card, or typed ("עקוב
אחרי עומר אדם", "follow Barby"): the names the events know that fit are offered as buttons, one tap saves.
A word alert (kind q, conversation.py) goes through the same ``save``."""

from __future__ import annotations

from collections import Counter
from typing import TYPE_CHECKING

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.orm import Session

from partylinks.bot.core import usage
from partylinks.bot.core.phrases import label, say
from partylinks.bot.core.reply import Button, Reply
from partylinks.bot.models import BotAlertRow, BotChatRow
from partylinks.config import Settings
from partylinks.db import EventRow, lineup_contains, lineup_has, upcoming_filter

if TYPE_CHECKING:
    from partylinks.bot.core.conversation import Conversation

KINDS = ("q", "artist", "venue")
ICON = {"q": "🔔", "artist": "🎤", "venue": "📍"}
PICK = "fp:"  # a typed follow's button: {PICK}{index into the chat's pending_follows}
NAME_MAX = 100  # alerts.criteria.Criteria.q
CANDIDATES = 3  # names offered of each kind when none is exact
SCAN = 300  # lineups read to find the artists that contain a typed name


def clause(kind: str, name: str) -> ColumnElement[bool]:
    """The events an artist or venue alert matches."""
    if kind == "artist":
        return lineup_has(name)
    return func.lower(EventRow.venue_name) == func.lower(name)  # ix_events_venue_name_lower


def asked(text: str, cfg: Settings) -> str | None:
    """The name in "follow X" (``text`` cleaned: understand.clean), without "shows of" and the like; None
    when ``text`` is not a follow."""
    bot = cfg.bot
    for opening in sorted(bot.follow_words, key=len, reverse=True):
        if text.startswith(opening):
            name = text.removeprefix(opening).strip()
            for filler in sorted(bot.follow_fillers, key=len, reverse=True):
                if name.startswith(filler + " "):
                    name = name.removeprefix(filler).strip()
                    break
            return name
    return None


def candidates(session: Session, name: str) -> list[tuple[str, str]]:
    """(kind, name as the events spell it) that ``name`` may mean, among upcoming events: the exact artist
    and venue when there are; else the artists and venues whose names contain it, most events first."""
    upcoming = upcoming_filter()
    exact: list[tuple[str, str]] = []
    for lineup in session.scalars(select(EventRow.lineup).where(upcoming, lineup_has(name)).limit(5)):
        if found := next((a for a in lineup or [] if a.casefold() == name.casefold()), None):
            exact.append(("artist", found))
            break
    venue = session.scalar(
        select(EventRow.venue_name).where(upcoming, clause("venue", name))
        .group_by(EventRow.venue_name).order_by(func.count().desc()).limit(1)
    )  # fmt: skip
    if venue:
        exact.append(("venue", venue))
    if exact:
        return exact
    artists: Counter[str] = Counter()
    for lineup in session.scalars(select(EventRow.lineup).where(upcoming, lineup_contains(name)).limit(SCAN)):
        artists.update({a for a in lineup or [] if name.casefold() in a.casefold() and len(a) <= NAME_MAX})
    escaped = name.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    venues = session.scalars(
        select(EventRow.venue_name).where(upcoming, EventRow.venue_name.ilike(f"%{escaped}%", escape="\\"))
        .group_by(EventRow.venue_name).order_by(func.count().desc()).limit(CANDIDATES)
    ).all()  # fmt: skip
    shown: list[tuple[str, str]] = [("artist", a) for a, _ in artists.most_common(CANDIDATES)]
    return shown + [("venue", v) for v in venues if v and len(v) <= NAME_MAX]


def save(session: Session, chat: BotChatRow, kind: str, name: str, limit: int) -> str:
    """One alert of the chat: the key of what to say (alert_saved / follow_saved / alert_exists / alert_full).
    A word alert of the same name (any case) becomes the artist / venue one; never the other way."""
    # Locked and read again: a second tap waits here, then finds the alert saved.
    session.scalar(
        select(BotChatRow).where(BotChatRow.id == chat.id).with_for_update().execution_options(populate_existing=True)
    )
    saved = "alert_saved" if kind == "q" else "follow_saved"
    mine = select(BotAlertRow).where(BotAlertRow.chat_ref == chat.id, func.lower(BotAlertRow.query) == func.lower(name))
    existing = session.scalars(mine.order_by(BotAlertRow.id)).first()  # any case: "the block" is "The Block"
    if existing is not None:
        if existing.active and (existing.kind == kind or kind == "q"):
            return "alert_exists"
        existing.active = True
        if kind != "q":
            existing.kind, existing.query = kind, name
        return saved
    count = session.scalar(
        select(func.count()).select_from(BotAlertRow).where(BotAlertRow.chat_ref == chat.id, BotAlertRow.active.is_(True))
    )  # fmt: skip
    if (count or 0) >= limit:
        return "alert_full"
    session.add(BotAlertRow(chat_ref=chat.id, query=name, kind=kind))
    return saved


def button(kind: str, name: str, lang: str, action: str) -> Button:
    return Button(label(f"follow_{kind}", lang, q=name), action)


async def offer(conv: Conversation, chat_id: str, lang: str, name: str) -> Reply:
    """A typed "follow X": the artists and venues it may be, and a word alert on X, each a button."""
    if len(name) < 2:
        return Reply(say("follow_how", lang))
    if len(name) > NAME_MAX:
        return Reply(say("alert_too_long", lang, n=NAME_MAX))

    def work(session: Session) -> list[list[str]]:
        chat = conv._chat(session, chat_id, lang)
        found = candidates(session, name)
        if not found and name.startswith("ה") and len(name) > 3:  # "הבארבי": the venue is "בארבי"
            found = candidates(session, name[1:])
        options = [[k, n] for k, n in found] + [["q", name]]
        chat.pending_follows = options
        usage.record(session, conv.channel, chat_id, "follow_ask", q=name, results=len(found))
        return options

    options = await conv._in_db(work)
    buttons = [[button(k, n, lang, f"{PICK}{i}")] for i, (k, n) in enumerate(options)]
    return Reply(say("follow_pick" if len(options) > 1 else "follow_unknown", lang, q=name), buttons=buttons)


async def pick(conv: Conversation, chat_id: str, lang: str, arg: str) -> Reply:
    """A typed follow's button: that alert, saved."""
    limit = conv.settings().bot.max_alerts

    def work(session: Session) -> tuple[str, str]:
        chat = conv._chat(session, chat_id, lang)
        options = chat.pending_follows or []
        if not (arg.isascii() and arg.isdigit()) or int(arg) >= len(options):
            return "alert_none_pending", ""
        kind, name = options[int(arg)]
        if kind not in KINDS:
            return "alert_none_pending", ""
        chat.pending_follows = None
        key = save(session, chat, kind, name, limit)
        usage.record(session, conv.channel, chat_id, f"follow_{kind}" if key.endswith("saved") else key, q=name)
        return key, name

    key, name = await conv._in_db(work)
    return Reply(say(key, lang, q=name, n=limit))
