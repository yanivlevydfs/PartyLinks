"""Megatickets (megatickets.co.il).

robots.txt disallows ``/api/`` and ``/search``, so only public pages are read.
Listing: the ``/events`` page links every Israeli event as ``/events/<slug>``
(the site's ``/festivals`` are travel packages abroad and are not collected).
Details: each event page carries a schema.org ``MusicEvent`` JSON-LD block (dates,
venue, performers, ticket offers with availability) - parsed with the generic
schema.org parser shared with Chillz. The age limit only exists in the page's
React payload (``ageRestriction``) and is read from there.

The page's body is read too (``page_notes``, since 4.12.2026): the JSON-LD's description is only the "about"
section, while the page also shows a badge line ("מופע LIVE · נגנים ואורחים מיוחדים"), each artist's set or stage
("Producer Set | Retro Vibe", "EDM Stage") and an untitled info block under the tickets (doors and show times, age,
partners). They join the description; the info block's map / Waze links and the venue's own blurb are left out.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator

from selectolax.lexbor import LexborHTMLParser

from partylinks.models import ScrapedEvent
from partylinks.parsing import ParseError, clean_str, html_to_text, jsonld_nodes, schema_types, to_int
from partylinks.scrapers.base import BaseScraper, SourceSettings
from partylinks.scrapers.chillz import EVENT_TYPES, parse_page

# Inside the RSC payload the JSON is string-escaped: \"ageRestriction\":\"הכניסה מגיל 23+\"
_AGE = re.compile(r'ageRestriction\\?"\s*:\s*\\?"([^"\\]*)')
_NUMBER = re.compile(r"\d+")


class MegaticketsSettings(SourceSettings):
    site_url: str
    list_path: str
    event_page_path: str  # must contain "{slug}"


class MegaticketsScraper(BaseScraper[MegaticketsSettings]):
    name = "megatickets"
    settings_model = MegaticketsSettings

    async def scrape(self) -> AsyncIterator[ScrapedEvent]:
        slugs = await self._list_slugs()
        self.log.debug("listed %d events", len(slugs))
        async for event in self.stream_isolated(slugs, self._fetch_event, label=lambda s: s):
            yield event

    async def _list_slugs(self) -> list[str]:
        s = self.settings
        prefix = re.escape(s.event_page_path.split("{slug}")[0])
        page = await self.get_text(s.site_url + s.list_path)
        # The one listing holds every event (no pagination, filters or categories).
        return list(dict.fromkeys(re.findall(rf'href="{prefix}([^"/?#]+)"', page)))

    async def _fetch_event(self, slug: str) -> ScrapedEvent:
        url = self.settings.site_url + self.settings.event_page_path.format(slug=slug)
        return parse_event(await self.get_text(url), url, self.timezone)


def parse_event(page_html: str, url: str, default_tz: str) -> ScrapedEvent:
    event = parse_page(page_html, url, default_tz)
    if event is None:
        raise ParseError(f"{url}: no schema.org event on the page")
    node = next(n for n in jsonld_nodes(page_html) if schema_types(n) & EVENT_TYPES and n.get("name"))
    address = (node.get("location") or {}).get("address") or {}
    age_match = _AGE.search(page_html)
    age_text = clean_str(age_match.group(1)) if age_match else None
    age_number = _NUMBER.search(age_text or "")
    data = event.model_dump()
    data.update(
        source=MegaticketsScraper.name,
        artist_profiles=[{**p, "source": MegaticketsScraper.name} for p in data["artist_profiles"]],
        # streetAddress already ends with the city.
        description="\n\n".join(t for t in page_notes(page_html, event.description) if t) or None,
        address=clean_str(address.get("streetAddress")) or event.address,
        city=clean_str(address.get("addressLocality")) or event.city,
        # /api/og/... is a generated share card on a robots-disallowed path, not artwork.
        images=[i for i in event.images if "/api/" not in i],
        image_url=None,
        min_age=to_int(age_number.group()) if age_number else None,
        extra={**event.extra, "age_restriction": age_text},
    )
    return ScrapedEvent.model_validate(data)  # re-validated so the artwork merge sees the filtered images


def page_notes(page_html: str, about: str | None) -> list[str | None]:
    """The page's text blocks in order: its badge line, the "about" text (the JSON-LD's), the lineup with each
    artist's set or stage, and the untitled info block under the tickets (doors, show time, age, partners)."""
    tree = LexborHTMLParser(page_html)
    badges = [t for d in tree.css("section div.rounded-full[style]") if (t := clean_str(d.text()))]
    blocks = [" · ".join(badges) if badges else None, about]
    main = tree.css_first("main")
    for section in main.css("section") if main is not None else []:
        heading = section.css_first("h2")
        title = clean_str(heading.text()) if heading is not None else None
        if title == "ליין-אפ":
            lines = []
            for card in section.css("div.group"):
                # A note may run over lines ("Mainstage\nProducer Set | Retro Vibe"): one part each.
                words = [line.strip() for p in card.css("p") for line in p.text().splitlines() if line.strip()]
                if words:
                    lines.append("• " + " · ".join(words))
            blocks.append("\n".join(lines) or None)
        elif title is None and (prose := section.css_first("div.prose")) is not None:
            for a in prose.css("a"):
                href = a.attributes.get("href") or ""
                if "google.com/maps" in href or "waze.com" in href:
                    a.decompose()
            text = html_to_text(prose.html) or ""
            # The separator left between the two removed map links: a line of a lone dot.
            blocks.append("\n".join(line for line in text.splitlines() if line.strip(" ·")) or None)
    return blocks
