"""/holiday/<key> and /holidays as crawlers see them: the holiday's events with a FAQ, and the coming holidays.
Also what the holiday genres' landing pages (/genre/christmas, /city/jerusalem/christmas) and llms.txt take from
here: the holiday's dates, its page and its genres' pages."""

from __future__ import annotations

from datetime import date, datetime
from html import escape
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from partylinks import seo
from partylinks.config import Settings
from partylinks.holiday_pages.core import Holiday, upcoming, where, with_pages

TEXT = {
    "he": {
        "index": "חגים: מה עושים בחגי ישראל", "index_desc": "מסיבות, הופעות ואירועים לכל חגי ישראל: חנוכה, פורים, פסח, יום העצמאות, שבועות, ראש השנה, סוכות ועוד.",
        "index_intro": "החגים הקרובים בישראל, כל אחד עם התאריכים שלו ומספר האירועים: מסיבות, הופעות, הצגות ופעילויות לילדים מכל אתרי הכרטיסים במקום אחד.",
        "title": "מה עושים ב{name}? מסיבות, הופעות ואירועים", "desc": "כל האירועים ב{name} ({dates}): מסיבות, הופעות, הצגות ופעילויות לילדים, עם מחירים וכרטיסים.",
        "intro": "כל האירועים של {name}, מערב החג ועד סופו ({dates}), מכל אתרי הכרטיסים במקום אחד.", "scope": "ב{name}", "events": "אירועים",
        "when_q": "מתי {name} {year}?", "when_a": "{name} {year}: מ־{start} (ערב החג) עד {end}.",
        "season_a": "עונת {name} {year}: מ־{start} עד {end}. ב-{site} מופיעים בה אירועי {name} בלבד.",
        "next_q": "מה החג הבא?", "next_a": "{name}, {start}–{end}: {n} אירועים ב-{site}.",
        "more": "עוד לחג", "all": "כל החגים", "genres": "קטגוריות של חגים",
    },
    "en": {
        "index": "Holidays: what's on for Israel's holidays", "index_desc": "Parties, concerts and events for every Israeli holiday: Hanukkah, Purim, Passover, Independence Day, Shavuot, Rosh Hashanah, Sukkot and more.",
        "index_intro": "The coming holidays in Israel, each with its dates and number of events: parties, concerts, shows and kids' activities from every ticketing site in one place.",
        "title": "What's on for {name}: parties, concerts and events", "desc": "Every event for {name} ({dates}): parties, concerts, shows and kids' activities, with prices and tickets.",
        "intro": "Every event for {name}, from the eve to its last day ({dates}), from every ticketing site in one place.", "scope": "for {name}", "events": "events",
        "when_q": "When is {name} {year}?", "when_a": "{name} {year}: from {start} (the eve) to {end}.",
        "season_a": "The {name} season {year}: from {start} to {end}. {site} lists only {name} events in it.",
        "next_q": "What is the next holiday?", "next_a": "{name}, {start}–{end}: {n} events on {site}.",
        "more": "More for the holiday", "all": "All holidays", "genres": "Holiday categories",
    },
}  # fmt: skip


def _dates(h: Holiday) -> str:
    return h.start.strftime("%d.%m") + (f"–{h.end.strftime('%d.%m')}" if h.end != h.start else "")


def _day(d: date) -> str:
    return d.strftime("%d.%m.%Y")


def _today(cfg: Settings) -> datetime:
    return datetime.now(ZoneInfo(cfg.timezone))


def _art(cfg: Settings, key: str) -> str | None:
    """The holiday's drawn sharing picture (holiday_pages.art, web/public/holidays/<art>-og.webp)."""
    art = cfg.holiday_pages.art.get(key)
    return f"{cfg.site.base_url}/holidays/{art}-og.webp" if art else None


def holiday_genres(cfg: Settings) -> list[str]:
    """The holidays' own genres (enrichment.genre_groups.g_holidays: Christmas, Christmas markets, Hanukkah...)."""
    return list(cfg.enrichment.genre_groups.get("g_holidays", []))


def _related(h: Holiday, genre: str, cfg: Settings) -> bool:
    """A holiday genre of this holiday: its season's genre, its own key, or a genre named after it ("שווקי חג
    המולד" names "חג המולד", "סילבסטר" is New Year's; names: holiday_pages.names)."""
    if genre in (h.genre, h.key):
        return True
    labels = {seo.genre_label(genre, "he").casefold(), seo.genre_label(genre, "en").casefold()}
    names = [n.casefold() for n in cfg.holiday_pages.names.get(h.key, [])]
    return any(n in label for n in names for label in labels)


def genres_of(h: Holiday, cfg: Settings) -> list[str]:
    return [g for g in holiday_genres(cfg) if _related(h, g, cfg)]


def when_faq(h: Holiday, cfg: Settings, lang: str) -> tuple[str, str]:
    """The question "When is Hanukkah 2026?", answered with the dates the site lists it on (the search's calendar; a season
    holiday's season, holiday_pages.seasons)."""
    t, name = TEXT[lang], h.name(lang)
    answer = t["season_a" if h.genre else "when_a"]
    return t["when_q"].format(name=name, year=h.start.year), answer.format(
        name=name, year=h.start.year, start=_day(h.start), end=_day(h.end), site=cfg.site.name
    )


def _faq_ld(faq: list[tuple[str, str]]) -> dict[str, Any]:
    return {
        "@context": "https://schema.org",
        "@type": "FAQPage",
        "mainEntity": [
            {"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in faq
        ],
    }


def _faq_html(faq: list[tuple[str, str]], lang: str) -> str:
    items = "".join(f"<h3>{escape(q)}</h3><p>{escape(a)}</p>" for q, a in faq)
    return f"<section><h2>{'שאלות נפוצות' if lang == 'he' else 'FAQ'}</h2>{items}</section>"


def _nav(title: str, links: list[tuple[str, str]]) -> str:
    if not links:
        return ""
    items = "".join(f'<li><a href="{escape(p)}">{escape(n)}</a></li>' for p, n in links)
    return f"<nav><h2>{escape(title)}</h2><ul>{items}</ul></nav>"


def _genre_links(session: Session, cfg: Settings, lang: str, genres: list[str], cities: bool) -> list[tuple[str, str]]:
    """The genres' own pages (those that have one) and, with ``cities``, their city pages."""
    pages = seo.genre_counts(session, cfg)
    out = [(f"/genre/{g}", seo.genre_label(g, lang)) for g in genres if g in pages]
    if cities:
        by_city = seo.city_genre_counts(session, cfg)
        for c in seo.city_pages(session, cfg):
            in_c = f"ב{c.he}" if lang == "he" else f"in {c.en}"
            out += [
                (f"/city/{c.key}/{g}", f"{seo.genre_label(g, lang)} {in_c}")
                for g in genres
                if g in by_city.get(c.he, {})
            ]
    return out


def holiday_page(session: Session, cfg: Settings, lang: str, key: str) -> seo.Page | None:
    pages = with_pages(session, cfg, _today(cfg).date())
    found = next(((h, n) for h, n in pages if h.key == key), None)
    if found is None:
        return None  # no such holiday, or too few events on it yet
    h, _ = found
    t, name, dates = TEXT[lang], h.name(lang), _dates(h)
    title = t["title"].format(name=name)
    rows = seo._upcoming(session, *where(h, cfg), limit=cfg.seo.landing_rows)
    faq = [when_faq(h, cfg, lang), *seo._faq(seo.landing_facts(session, cfg, *where(h, cfg)), lang, t["scope"].format(name=name), cfg.site.name)]
    path = f"/holiday/{h.key}"
    links = _genre_links(session, cfg, lang, genres_of(h, cfg), cities=True)
    others = [(f"/holiday/{o.key}", o.name(lang)) for o, _ in pages if o.key != h.key]
    listed = rows[: cfg.seo.list_limit]
    return seo.Page(
        title=f"{title} · {cfg.site.name}",
        description=t["desc"].format(name=name, dates=dates),
        path=path,
        lang=lang,
        image=_art(cfg, h.key) or (seo._cover(cfg, rows[0]) if rows else None),
        jsonld=[seo._event_item_list(listed, cfg, title), _faq_ld(faq),
                seo._breadcrumbs(cfg, lang, (t["index"], "/holidays"), (title, path))],
        body=f"<h1>{escape(title)}</h1><p>{escape(t['intro'].format(name=name, dates=dates))}</p>"
        + seo._event_list_html(listed, cfg, lang)
        + _faq_html(faq, lang)
        + _nav(t["more"], links)
        + _nav(t["all"], [("/holidays", t["index"]), *others]),
    )  # fmt: skip


def holidays_page(session: Session, cfg: Settings, lang: str) -> seo.Page:
    t = TEXT[lang]
    pages = with_pages(session, cfg, _today(cfg).date())
    items = "".join(
        f'<li><a href="/holiday/{h.key}">{escape(h.name(lang))}</a> · '
        f'<time datetime="{h.start.isoformat()}">{_dates(h)}</time> · {n} {t["events"]}</li>'
        for h, n in pages
    )
    faq: list[tuple[str, str]] = []
    if pages:
        first, n = pages[0]
        start, end = _day(first.start), _day(first.end)
        faq.append(
            (t["next_q"], t["next_a"].format(name=first.name(lang), start=start, end=end, n=n, site=cfg.site.name))
        )
        faq += [when_faq(h, cfg, lang) for h, _ in pages]
    item_list = {
        "@context": "https://schema.org",
        "@type": "ItemList",
        "name": t["index"],
        "itemListElement": [
            {"@type": "ListItem", "position": i, "url": seo._url(cfg, f"/holiday/{h.key}", lang),
             "name": t["title"].format(name=h.name(lang))}
            for i, (h, _) in enumerate(pages, start=1)
        ],
    }  # fmt: skip
    image = next((a for h, _ in pages if (a := _art(cfg, h.key))), None)
    genres = _genre_links(session, cfg, lang, holiday_genres(cfg), cities=False)
    return seo.Page(
        title=f"{t['index']} · {cfg.site.name}",
        description=t["index_desc"],
        path="/holidays",
        lang=lang,
        image=image,
        jsonld=[item_list, *([_faq_ld(faq)] if faq else []), seo._breadcrumbs(cfg, lang, (t["index"], "/holidays"))],
        body=f"<h1>{escape(t['index'])}</h1><p>{escape(t['index_intro'])}</p><ul>{items}</ul>"
        + (_faq_html(faq, lang) if faq else "")
        + _nav(t["genres"], genres),
    )  # fmt: skip


def for_genre(
    session: Session, cfg: Settings, lang: str, genre: str
) -> tuple[list[tuple[str, str]], list[tuple[str, str]]] | None:
    """A holiday genre's landing page (/genre/christmas, /city/jerusalem/christmas): the "when" question of its
    coming holiday, and links to that holiday's page and /holidays. None: not a holiday genre."""
    if genre not in holiday_genres(cfg):
        return None
    t = TEXT[lang]
    today = _today(cfg).date()
    h = next((x for x in upcoming(cfg, today) if _related(x, genre, cfg)), None)
    if h is None:
        return [], [("/holidays", t["all"])]
    with_page = {x.key for x, _ in with_pages(session, cfg, today)}
    links = [(f"/holiday/{h.key}", t["title"].format(name=h.name(lang)))] if h.key in with_page else []
    return [when_faq(h, cfg, lang)], [*links, ("/holidays", t["all"])]


def llms_lines(session: Session, cfg: Settings) -> list[str]:
    """llms.txt's holiday section: each holiday page with its dates, its events and its genres' pages."""
    pages = with_pages(session, cfg, _today(cfg).date())
    if not pages:
        return []
    base = cfg.site.base_url
    genre_pages = seo.genre_counts(session, cfg)
    lines = [
        "## Holidays (live pages listing every event on the holiday; Hebrew, English with `?lang=en`)",
        f"- [All holidays]({base}/holidays?lang=en): the coming Israeli holidays, their dates and event counts",
    ]
    for h, n in pages:
        kind = f"{h.en} events through its season" if h.genre else "every event from the eve to the last day"
        genres = [g for g in genres_of(h, cfg) if g in genre_pages]
        also = ", ".join(f"[{seo.genre_label(g, 'en')}]({base}/genre/{g}?lang=en)" for g in genres)
        lines.append(
            f"- [{h.en} / {h.he}]({base}/holiday/{h.key}?lang=en): {_day(h.start)}–{_day(h.end)}, {n} events, {kind}"
            + (f"; categories: {also}" if also else "")
        )
    return [*lines, ""]


def paths(session: Session, cfg: Settings) -> list[tuple[str, str, str]]:
    """(path, Hebrew name, English name) of the holiday pages, for the sitemap and the home page's links."""
    pages = with_pages(session, cfg, _today(cfg).date())
    return [("/holidays", "חגים", "Holidays"), *((f"/holiday/{h.key}", h.he, h.en) for h, _ in pages)] if pages else []
