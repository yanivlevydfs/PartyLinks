"""``/plan/<id>`` rendered on the server, for link previews (WhatsApp reads the title and the poster); the web app
then shows the poll. Never indexed."""

from __future__ import annotations

from html import escape
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from partylinks.db import EventRow
from partylinks.plans.models import PlanEventRow, PlanRow
from partylinks.plans.service import live

TEXT = {
    "he": {"title": "מי בא איתי?", "desc": "לחצו ותגידו אם אתם באים", "which": "איזו מסיבה?", "which_desc": "לחצו ובחרו לאן הולכים",
           "going": "הולכים ל"},
    "en": {"title": "Who's coming?", "desc": "Tap to say if you're in", "which": "Which party?", "which_desc": "Tap and pick where we go",
           "going": "We're going to "},
}  # fmt: skip


def register_page(app: FastAPI, page: Any) -> None:
    """``page`` is ``seo.register``'s cached renderer."""
    from partylinks import seo  # local: seo calls this from its register()

    def plan_page(session: Session, cfg: Any, lang: str, plan_id: str) -> Any:
        plan = session.get(PlanRow, plan_id)
        rows = (
            live(session, [plan.event_id, *([plan.decided_event_id] if plan.decided_event_id else [])]) if plan else {}
        )
        row = rows.get(plan.event_id) if plan else None
        if plan is None or row is None:
            return None
        t = TEXT[lang]
        decided = rows.get(plan.decided_event_id or "")
        if decided is not None:  # "we're going to X": the preview says where, when and where we meet
            when = seo._when(decided, cfg, lang)
            meet = " · ".join(x for x in (plan.meet_time, plan.meet_place) if x)
            title, desc = (
                f"🎉 {t['going']}{decided.title}",
                " · ".join(x for x in (when, decided.venue_name or decided.city, meet) if x),
            )
            row = decided
        else:
            when = seo._when(row, cfg, lang)
            others = session.scalars(
                select(EventRow.title).join(PlanEventRow, PlanEventRow.event_id == EventRow.id)
                .where(PlanEventRow.plan_id == plan_id).order_by(PlanEventRow.position)
            ).all()  # fmt: skip
            if others:  # "which party?": every option in the preview
                titles = [row.title, *others]
                title, desc = f"{t['which']} {' / '.join(titles)}", f"{when} · {t['which_desc']}"
            else:
                title, desc = (
                    f"{t['title']} {row.title}",
                    " · ".join(x for x in (when, row.venue_name or row.city, t["desc"]) if x),
                )
        return seo.Page(
            title=seo._clip(title, 110), description=desc, path=f"/plan/{plan_id}", lang=lang,
            image=seo._cover(cfg, row), noindex=True,
            body=f"<h1>{escape(title)}</h1><p>{escape(when)}</p>",
        )  # fmt: skip

    @app.get("/plan/{plan_id}", include_in_schema=False)
    def plan(plan_id: str, request: Request) -> HTMLResponse:
        return page(request, lambda s, c, lang: plan_page(s, c, lang, plan_id))  # type: ignore[no-any-return]
