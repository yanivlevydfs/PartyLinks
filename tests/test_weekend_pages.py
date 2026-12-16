"""/city/<key>/<genre>/weekend and /tonight ("טכנו בתל אביב בסופ״ש"), and the sitemap's sections: what search engines find first."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from pathlib import Path
from urllib.parse import urlsplit
from xml.etree import ElementTree
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from partylinks.api import create_app
from partylinks.seo import sitemap_sections, sitemap_urls
from tests.test_storage_api import event, seed, settings_for


def _coming_friday(tz: ZoneInfo) -> datetime:
    now = datetime.now(tz)
    friday = datetime.combine(now.date() + timedelta(days=(4 - now.weekday()) % 7), time(22), tzinfo=tz)
    return friday if friday > now else friday + timedelta(days=7)


def test_a_genre_in_a_city_has_a_weekend_page(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    friday = _coming_friday(ZoneInfo(settings.timezone))
    coming = [event(f"w{i}", friday, title=f"Techno club {i}", venue_name=f"Club {i}") for i in range(3)]
    later = event("later", friday + timedelta(days=11), title="Techno later", venue_name="Club later")
    seed(settings, [*coming, later])
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        path = "/city/tel-aviv/techno/weekend"
        page = client.get(path)
        assert page.status_code == 200 and "טכנו בתל אביב בסופ״ש" in page.text and "index, follow" in page.text
        assert "Techno club 1" in page.text and "Techno later" not in page.text
        assert "this weekend" in client.get(f"{path}?lang=en").text
        for gone in ("techno/now", "karaoke/weekend", "weekend/weekend", "techno/someday"):
            assert client.get(f"/city/tel-aviv/{gone}").status_code == 410, gone
        # Linked from the genre's page, the city's weekend and the genre's weekend, and listed for search engines.
        for near in ("/city/tel-aviv/techno", "/city/tel-aviv/weekend", "/genre/techno/weekend"):
            assert f'href="{path}"' in client.get(near).text, near
        assert f'href="{path}"' not in client.get("/").text
        assert f"{path}<" in client.get("/sitemap-pages-1.xml").text
        info = client.get("/landing-info", params={"path": path}).json()
        assert "טכנו בתל אביב בסופ״ש" in info["title"] and info["city"]["he"] == "תל אביב"


def test_a_genre_in_a_city_has_a_page_for_tonight(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    tonight = datetime.combine(
        datetime.now(ZoneInfo(settings.timezone)).date(), time(23, 30), tzinfo=ZoneInfo(settings.timezone)
    )
    seed(settings, [event(f"t{i}", tonight, title=f"Techno club {i}", venue_name=f"Club {i}") for i in range(3)])
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        path = "/city/tel-aviv/techno/tonight"
        page = client.get(path)
        assert page.status_code == 200 and "טכנו בתל אביב הערב" in page.text and "Techno club 1" in page.text
        for near in ("/city/tel-aviv/techno", "/city/tel-aviv/tonight", "/genre/techno/tonight"):
            assert f'href="{path}"' in client.get(near).text, near


def test_the_sitemap_lists_israels_coming_events_apart_from_the_rest(tmp_path: Path) -> None:
    """15.12.2026: 22k coming events in Israel were lost among 256k, most of them abroad."""
    settings = settings_for(tmp_path)
    now = datetime.now(ZoneInfo(settings.timezone)).replace(hour=21, minute=0)
    db = seed(settings, [
        event("near", now + timedelta(days=2), title="Near", venue_name="A"),
        event("far", now + timedelta(days=40), title="Far", venue_name="B"),
        event("abroad", now + timedelta(days=2), title="Abroad", venue_name="C", address="Paris, France", country="FR"),
    ])  # fmt: skip
    with db.session() as session:
        sections = sitemap_sections(session, settings)
        urls = sitemap_urls(session, settings)
    count = lambda name: sum("/e/" in u or "/event/" in u for u in sections[name])
    assert (count("pages"), count("soon"), count("")) == (0, 2, 4)  # Hebrew and English
    assert len(urls) == len(set(urls)) == sum(map(len, sections.values()))


def test_the_numbered_sitemaps_submitted_before_the_split_still_answer(tmp_path: Path) -> None:
    """/sitemap-1.xml and /sitemap-2.xml were submitted to Search Console on 15.12.2026, before the split."""
    settings = settings_for(tmp_path)
    settings.seo.sitemap_part_urls = 100
    now = datetime.now(ZoneInfo(settings.timezone)).replace(hour=12, minute=0)
    paris = {"address": "Paris, France", "country": "FR", "venue_name": "C"}
    seed(settings, [
        event("near", now + timedelta(days=2), title="Near", venue_name="A"),
        *(event(f"p{i}", now + timedelta(days=2 + i), title=f"Abroad {i}", **paris) for i in range(60)),
    ])  # fmt: skip
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        index = client.get("/sitemap.xml").text
        found: list[str] = []
        for part in ("1", "2"):
            answer = client.get(f"/sitemap-{part}.xml")
            assert answer.status_code == 200 and answer.headers["content-type"].startswith("application/xml")
            root = ElementTree.fromstring(answer.content)
            assert root.tag.endswith("}urlset") and f"/sitemap-{part}.xml<" in index
            found += [loc.text or "" for loc in root.iter("{http://www.sitemaps.org/schemas/sitemap/0.9}loc")]
        assert len(found) == len(set(found)) > 100
        # What they hold now: pages abroad first, then events; Israel's near event has a file of its own.
        assert "/abroad/" in found[0] and sum("/e/" in u for u in found) == 120
        for gone in ("3", "999"):
            assert client.get(f"/sitemap-{gone}.xml").status_code == 410 and f"/sitemap-{gone}.xml" not in index


def test_every_sitemap_file_follows_the_official_schema(tmp_path: Path) -> None:
    """sitemaps.org's sitemap.xsd / siteindex.xsd: its own tags alone, all of them, in its order (16.12.2026)."""
    ns = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
    settings = settings_for(tmp_path)
    now = datetime.now(ZoneInfo(settings.timezone)).replace(hour=21, minute=0)
    paris = {"address": "Paris, France", "country": "FR", "venue_name": "C"}
    seed(settings, [
        event("near", now + timedelta(days=2), title="Near", venue_name="A", lineup=["Dana"]),
        event("far", now + timedelta(days=40), title="Far", venue_name="B"),
        event("abroad", now + timedelta(days=2), title="Abroad", **paris),
    ])  # fmt: skip
    today = date.today() + timedelta(days=1)  # the machine's day may trail Israel's
    with TestClient(create_app(settings, start_scheduler=False)) as client:
        index = ElementTree.fromstring(client.get("/sitemap.xml").content)
        assert index.tag == f"{ns}sitemapindex"
        assert {tuple(e.tag for e in part) for part in index} == {(f"{ns}loc", f"{ns}lastmod")}
        ranks: dict[str, tuple[str, str]] = {}
        for part in index:
            xml = ElementTree.fromstring(client.get(urlsplit(part[0].text or "").path).content)
            assert xml.tag == f"{ns}urlset" and part[1].text == max(url[1].text or "" for url in xml)
            for url in xml:
                assert [e.tag for e in url] == [ns + t for t in ("loc", "lastmod", "changefreq", "priority")]
                loc, modified, freq, priority = (e.text or "" for e in url)
                assert date.fromisoformat(modified) <= today and 0 <= float(priority) <= 1, loc
                assert freq in {"always", "hourly", "daily", "weekly", "monthly", "yearly", "never"}, loc
                ranks[loc.removeprefix(settings.site.base_url)] = (freq, priority)
    assert ranks["/"] == ("hourly", "1.0") and ranks["/terms?lang=en"] == ("yearly", "0.1")
    assert {r for loc, r in ranks.items() if loc.startswith(("/e/", "/event/"))} == {("daily", "0.8"), ("weekly", "0.6"), ("weekly", "0.4")}
