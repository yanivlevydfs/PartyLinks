from __future__ import annotations

import json
import re
from pathlib import Path

from fastapi.testclient import TestClient

from partylinks import seo
from partylinks.api import create_app
from tests.test_storage_api import settings_for

TEMPLATE = '<html lang="he" dir="rtl"><head><!--seo--></head><body><div id="root"></div></body></html>'
SITE_DATA = re.compile(r'<script id="site-data" type="application/json">(.*?)</script>', re.DOTALL)


def test_rendered_page_carries_site_data(tmp_path: Path) -> None:
    """GET /site's answer is in the page itself (web/src/main.tsx seeds its cache with it): the first paint has the
    hour's headline, not "לאן יוצאים?" that changes when /site answers (the owner, 4.12.2026)."""
    settings = settings_for(tmp_path)
    site = {"hero_titles": [{"days": [], "start": 5, "end": 5, "he": "סופ״ש! </script>", "en": "Weekend!"}]}
    html = seo.render(TEMPLATE, seo.Page("t", "d", "/", "he"), settings, site=site)
    raw = SITE_DATA.search(html)
    assert raw is not None
    assert json.loads(raw.group(1)) == site  # "<" escaped: the script ends where it should
    assert "site-data" not in seo.render(TEMPLATE, seo.Page("t", "d", "/", "he"), settings)


def test_site_payload_is_get_site(tmp_path: Path) -> None:
    """The copy in the page is the same as GET /site."""
    from partylinks.api import site_payload

    app = create_app(settings_for(tmp_path))
    with TestClient(app) as client:
        assert client.get("/site").json() == json.loads(json.dumps(site_payload(app), default=str))
