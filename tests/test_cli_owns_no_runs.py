"""A CLI command in production runs beside the live worker: it never marks the worker's runs as interrupted."""

from __future__ import annotations

import os

from sqlalchemy import select

from partylinks import cli
from partylinks.db import Database, ScrapeRunRow, utcnow


def test_cleanup_leaves_the_workers_running_runs_alone() -> None:
    """ScrapeService(owns_runs=True) marked every "running" row interrupted: a `partylinks cleanup` or `scrape` over
    railway ssh cut the live worker's runs in the records (1.12.2026)."""
    db = Database(os.environ["PARTYLINKS_DATABASE__URL"])
    db.create_schema()
    with db.session() as session:
        session.add(ScrapeRunRow(source="goout", status="running", started_at=utcnow(), trigger="schedule"))
    assert cli._cleanup() == 0
    with db.session(write=False) as session:
        assert session.scalars(select(ScrapeRunRow.status)).all() == ["running"]
