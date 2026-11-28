"""/llms-full.txt by city and by genre: the index lists every city and genre with a landing page and its count, each
file lists only that city's or genre's upcoming events in Israel and links its landing page; an unknown key is 404."""

from __future__ import annotations

from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from partylinks.api import create_app
from tests.test_storage_api import event, seed, settings_for

TZ = ZoneInfo("Asia/Jerusalem")
BASE = "http://localhost:8000"


def test_llms_files_by_city_and_by_genre(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    night = datetime.combine(datetime.now(TZ).date() + timedelta(days=3), time(21), TZ)
    seed(settings, [
        *(event(f"t{i}", night + timedelta(minutes=i)) for i in range(3)),  # techno in Tel Aviv
        *(event(f"s{i}", night + timedelta(hours=1, minutes=i), title=f"Stand-up comedy show {i}",
                address="Haifa, Israel") for i in range(4)),
    ])  # fmt: skip
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        full = client.get("/llms-full.txt").text
        assert full.index("## Days") < full.index("## By city") < full.index("## By genre")
        assert f"- [תל אביב]({BASE}/llms/city/tel-aviv.md): 3 events" in full
        assert f"- [חיפה]({BASE}/llms/city/haifa.md): 4 events" in full
        assert f"({BASE}/llms/genre/techno.md): 3 events" in full
        assert f"({BASE}/llms/genre/stand_up.md): 4 events" in full

        tlv = client.get("/llms/city/tel-aviv.md")
        assert tlv.status_code == 200 and tlv.headers["content-type"].startswith("text/markdown")
        assert tlv.text.count(f"]({BASE}/e/") == 3 and "Stand-up" not in tlv.text
        assert f"On the site: {BASE}/city/tel-aviv" in tlv.text
        assert tlv.text.index("Techno night t0") < tlv.text.index("Techno night t2")  # soonest first

        comedy = client.get("/llms/genre/stand_up.md")
        assert comedy.status_code == 200 and comedy.text.count(f"]({BASE}/e/") == 4
        assert "Techno night" not in comedy.text and f"On the site: {BASE}/genre/stand_up" in comedy.text
        techno = client.get("/llms/genre/techno.md").text
        assert techno.count(f"]({BASE}/e/") == 3 and "Stand-up" not in techno

        assert client.get("/llms/city/no-such-town.md").status_code == 404
        assert client.get("/llms/genre/no_such_genre.md").status_code == 404
        assert client.get("/llms/city/eilat.md").status_code == 404  # a known city without events: no page
        assert client.get("/llms/city/tel-aviv.md?page=2").status_code == 404
