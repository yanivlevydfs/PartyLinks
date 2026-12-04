"""Short venue and artist links /v/<code> and /a/<code> (partylinks.page_codes)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select, update

from partylinks import page_codes
from partylinks.api import create_app
from partylinks.db import EventRow
from partylinks.page_codes import ArtistCodeRow, VenueCodeRow, artist_path, assign, fill, venue_path
from partylinks.seo import landing_info
from tests.test_storage_api import event, seed, settings_for


def test_every_upcoming_venue_gets_one_short_code_that_never_changes(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    future = datetime.now(UTC) + timedelta(days=2)
    db = seed(settings, [event("a", future, venue_name="בארבי"), event("b", future, venue_name="BARBY CLUB"),
                         event("c", future, venue_name="barby club"), event("d", future, venue_name="-")])  # fmt: skip
    assert fill(db) == 2  # "BARBY CLUB" / "barby club" are one venue; "-" names none
    assert fill(db) == 0  # once given, kept
    with db.session(write=False) as session:
        rows = {r.key: r.code for r in session.scalars(select(VenueCodeRow))}
        assert set(rows) == {"בארבי", "barby club"}
        assert all(len(c) == 8 for c in rows.values()) and len(set(rows.values())) == 2
        assert venue_path(session, "Barby Club") == f"/v/{rows['barby club']}"
        assert venue_path(session, "Nowhere") == "/venue/Nowhere"  # no code yet: the old address
        info = landing_info(session, settings, "he", f"/v/{rows['בארבי']}")
        assert info["venue"] == {"name": "בארבי", "path": f"/v/{rows['בארבי']}"}
        assert (info["venue_logo"], info["venue_links"]) == (None, [])  # no curated profile: no logo, no links


def test_a_clash_takes_the_next_candidate(tmp_path: Path, monkeypatch) -> None:
    settings = settings_for(tmp_path)
    db = seed(settings, [])
    monkeypatch.setattr(
        page_codes,
        "candidate",
        lambda seed, attempt=0: "xf6zmvtc" if attempt == 0 else f"xf6zmvt{'cnqbjsp5'[attempt]}",
    )
    with db.session() as session:
        codes = assign(session, "venue", {"a": "A", "b": "B"})
    assert sorted(codes.values()) == ["xf6zmvtc", "xf6zmvtn"]


def test_the_short_link_serves_the_page_and_the_old_address_moves_there(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    future = datetime.now(UTC) + timedelta(days=2)
    db = seed(settings, [event("a", future, venue_name="בארבי")])
    fill(db)
    with db.session(write=False) as session:
        code = session.scalar(select(VenueCodeRow.code))
    assert code is not None
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        page = client.get(f"/v/{code}")
        assert page.status_code == 200 and "בארבי" in page.text and f"/v/{code}" in page.text
        moved = client.get("/venue/%D7%91%D7%90%D7%A8%D7%91%D7%99", follow_redirects=False)
        assert moved.status_code == 301 and moved.headers["location"] == f"/v/{code}"
        assert client.get(f"/v/{code.upper()}", follow_redirects=False).headers["location"] == f"/v/{code}"
        assert client.get(f"/v/{code}/barby", follow_redirects=False).headers["location"] == f"/v/{code}"
        assert client.get("/v/zzzzzzzz").status_code == 410


def test_artists_get_short_links_too(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    settings.site.artists_verified_only = False
    future = datetime.now(UTC) + timedelta(days=2)
    db = seed(settings, [event("a", future)])
    with db.session() as session:  # the lineup as saved (enrichment keeps only names it knows)
        session.execute(
            update(EventRow).where(EventRow.id == "test:a").values(lineup=["ASTRIX", "Astrix", "Asher Swissa"])
        )
    assert fill(db, "artist") == 2  # one code for both spellings
    with db.session(write=False) as session:
        codes = {r.key: r.code for r in session.scalars(select(ArtistCodeRow))}
        assert set(codes) == {"astrix", "asher swissa"}
        assert artist_path(session, "ASTRIX") == f"/a/{codes['astrix']}"
        assert landing_info(session, settings, "he", f"/a/{codes['asher swissa']}")["artist"]["name"] == "Asher Swissa"
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        page = client.get(f"/a/{codes['astrix']}")
        assert page.status_code == 200 and "ASTRIX" in page.text.upper()
        moved = client.get("/artist/ASTRIX", follow_redirects=False)
        assert moved.status_code == 301 and moved.headers["location"] == f"/a/{codes['astrix']}"
        assert client.get("/a/zzzzzzzz").status_code == 410
        event_page = client.get("/e/" + client.get("/events").json()["items"][0]["code"]).text
        assert f"/a/{codes['astrix']}" in event_page  # the event page links the artist's short address
