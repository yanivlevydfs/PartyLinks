from __future__ import annotations

import json
import re
from pathlib import Path

from partylinks import seo
from partylinks.config import HeroTitle
from tests.test_storage_api import settings_for

TEMPLATE = '<html lang="he" dir="rtl"><head><!--seo--></head><body><div id="root"></div></body></html>'


def test_home_page_carries_the_hero_rules(tmp_path: Path) -> None:
    """The home headline's rules are in the page itself: the first paint has the hour's headline, not
    "לאן יוצאים?" that changes when GET /site answers (the owner, 4.12.2026)."""
    settings = settings_for(tmp_path)
    settings.site.hero_titles = [HeroTitle(days=["thu", "fri"], start=5, end=5, he="סופ״ש! </script>", en="Weekend!")]
    home = seo.render(TEMPLATE, seo.Page("t", "d", "/", "he"), settings)
    raw = re.search(r'<script id="hero-titles" type="application/json">(.*?)</script>', home, re.DOTALL)
    assert raw is not None
    assert json.loads(raw.group(1))[0]["he"] == "סופ״ש! </script>"  # "<" escaped: the script ends where it should
    # Other pages do not carry them.
    assert 'id="hero-titles"' not in seo.render(TEMPLATE, seo.Page("t", "d", "/now", "he"), settings)
