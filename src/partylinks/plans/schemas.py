"""What the plan endpoints take and give (``routes``, ``groups``)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from partylinks.accounts.models import Gender
from partylinks.plans.config import MAX_OPTIONS_CAP
from partylinks.plans.models import GROUP_NAME_LENGTH, MEET_PLACE_LENGTH, NAME_LENGTH, NOTE_LENGTH

MAX_SEATS = 8
Answer = Literal["yes", "maybe", "no"]
Ride = Literal["drive", "need"]


class PlanIn(BaseModel):
    event_id: str = Field(min_length=1, max_length=128)  # id or slug
    name: str | None = Field(default=None, max_length=GROUP_NAME_LENGTH)  # the group's name (signed in)


class NameIn(BaseModel):
    name: str = Field(max_length=GROUP_NAME_LENGTH)  # empty clears it


class OptionIn(BaseModel):
    event_id: str = Field(min_length=1, max_length=128)


class VoteIn(BaseModel):
    voter: str = Field(min_length=8, max_length=36, pattern=r"^[A-Za-z0-9-]+$")
    name: str = Field(min_length=1, max_length=NAME_LENGTH)
    answer: Answer
    picks: list[str] | None = Field(default=None, max_length=MAX_OPTIONS_CAP)  # option event ids (several events)
    ride: Ride | None = None
    seats: int | None = Field(default=None, ge=1, le=MAX_SEATS)  # with ride=drive
    gender: Gender | None = None  # signed in, also kept on the account
    note: str | None = Field(default=None, max_length=NOTE_LENGTH)  # None: keep the one there; "": clear it


class DecisionIn(BaseModel):
    """ "We're going to X": one of the plan's events, a meeting time ("21:30") and place, both optional."""

    event_id: str = Field(min_length=1, max_length=128)
    meet_time: str | None = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    meet_place: str | None = Field(default=None, max_length=MEET_PLACE_LENGTH)


class VoteOut(BaseModel):
    id: int  # the answer's number in the plan's list (for the creator's 🗑 and the page's "just answered"); no key
    name: str
    answer: Answer
    gender: Gender | None
    mine: bool
    picks: list[str]
    ride: Ride | None
    seats: int | None
    note: str | None


class DecisionOut(BaseModel):
    event_id: str
    meet_time: str | None
    meet_place: str | None


class PlanOut(BaseModel):
    id: str
    name: str | None
    owner: bool  # the viewer made it (may rename, delete, remove answers and options, decide)
    in_groups: bool  # it is in the viewer's "my groups" (made it, or answered signed in)
    event: Any  # option one: api.EventSummaryOut (imported late: api includes this router)
    options: list[Any]  # every event of the plan, option one first (one entry in a one-event plan)
    votes: list[VoteOut]
    max_options: int  # plans.max_options: the page offers "add a party" up to it
    decision: DecisionOut | None


class GroupOut(BaseModel):
    id: str
    name: str | None
    owner: bool
    event: Any  # option one: api.EventSummaryOut
    options: int
    answer: Answer | None  # the user's own
    going: int
    maybe: int
    seats: int  # free seats offered
    riders: int
    men: int  # of those in or maybe, by their own answer
    women: int
