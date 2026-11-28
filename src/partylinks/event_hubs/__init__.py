"""An event page's place in the site: the landing pages it belongs to (its city, its genres in that city,
its genres, its region, its country and city abroad, its holiday), its breadcrumb by place and category,
its schema.org type by category, and the one sentence that answers "what, where, when, how much".

Search engines and answer engines read an event page through the pages around it: a page linked from
"techno in Tel Aviv" and linking back to it, under a breadcrumb Israel > Tel Aviv > Techno in Tel Aviv,
is the techno party in Tel Aviv (Google: crawlable links with descriptive anchor text, a logical
breadcrumb; schema.org: the most specific Event subtype). Every link points to a page that exists now
(the landing pages' own thresholds), never to an empty one.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from partylinks.config import CitySettings, Settings
    from partylinks.db import EventRow
    from partylinks.seo import AbroadCity

# schema.org Event subtypes by genre (with its umbrella genres), first match wins: a kids' concert is a
# ChildrensEvent, a stand-up night with a lineup a ComedyEvent; music last, then plain Event.
EVENT_TYPES: list[tuple[str, frozenset[str]]] = [
    ("Festival", frozenset({"festival"})),
    ("ComedyEvent", frozenset({"stand_up", "improv"})),
    ("ChildrensEvent", frozenset({"kids", "parents_babies"})),
    ("TheaterEvent", frozenset({"theatre", "musicals", "drag_cabaret", "circus_magic"})),
    ("ScreeningEvent", frozenset({"cinema"})),
    ("SportsEvent", frozenset({"sport", "sports_matches", "running"})),
    ("ExhibitionEvent", frozenset({"exhibitions", "museums", "photography"})),
    ("FoodEvent", frozenset({"food", "tastings", "cooking_class", "fine_dining"})),
    ("BusinessEvent", frozenset({"conference", "hi_tech", "startups"})),
    ("EducationEvent", frozenset({"lectures", "workshops", "literature", "tours"})),
    ("DanceEvent", frozenset({"dance", "ballroom", "folk_dance", "latin_dance", "salsa"})),
    ("MusicEvent", frozenset({"g_parties", "g_live"})),
]


def event_type(row: EventRow, cfg: Settings) -> str:
    """The most specific schema.org Event type for the event's genres."""
    genres = set(cfg.enrichment.with_parents(list(row.genres or [])))
    found = next((t for t, members in EVENT_TYPES if genres & members), None)
    return found or ("MusicEvent" if row.lineup else "Event")


def _israel_city(session: Session, cfg: Settings, row: EventRow) -> CitySettings | None:
    from partylinks.seo import city_pages  # local: seo imports this module

    return (
        next((c for c in city_pages(session, cfg) if c.he == row.city), None) if row.city and not row.country else None
    )


def _abroad_city(session: Session, row: EventRow) -> AbroadCity | None:
    from partylinks.seo import abroad_cities

    if not row.city or not row.country:
        return None
    return next((c for c in abroad_cities(session) if c.code == row.country and row.city in c.spellings), None)


def _genres(row: EventRow, cfg: Settings) -> list[str]:
    """The event's own genres, then the umbrella genres above them (psytrance, trance, electronic): no filter families."""
    groups = set(cfg.enrichment.genre_groups)
    return [g for g in dict.fromkeys(cfg.enrichment.with_parents(list(row.genres or []))) if g not in groups]


def hubs(session: Session, cfg: Settings, lang: str, row: EventRow, limit: int = 12) -> list[tuple[str, str]]:
    """(path, anchor text) of every landing page this event is listed on, most specific first."""
    from partylinks.countries import country_name
    from partylinks.holiday_pages.pages import for_genre
    from partylinks.seo import (
        REGION_NAMES,
        abroad_city_subpages,
        abroad_countries,
        city_genre_counts,
        genre_counts,
        genre_label,
        region_pages,
    )

    he = lang == "he"
    genres = _genres(row, cfg)
    out: list[tuple[str, str]] = []
    if city := _israel_city(session, cfg, row):
        in_c = f"ב{city.he}" if he else f"in {city.en}"
        here = city_genre_counts(session, cfg).get(city.he, {})
        out += [(f"/city/{city.key}/{g}", f"{genre_label(g, lang)} {in_c}") for g in genres if g in here]
        out.append((f"/city/{city.key}", f"כל האירועים {in_c}" if he else f"All events {in_c}"))
    elif world := _abroad_city(session, row):
        in_w = world.in_he if he else f"in {world.en}"
        subs = set(abroad_city_subpages(session, cfg, world))
        out += [(f"{world.path}/{g}", f"{genre_label(g, lang)} {in_w}") for g in genres if g in subs]
        out.append((world.path, f"כל האירועים {in_w}" if he else f"All events {in_w}"))
    if row.country:
        slug = next((s for s, code in abroad_countries(session).items() if code == row.country), None)
        if slug:
            name = country_name(row.country, lang)
            out.append((f"/abroad/{slug}", f"אירועים ב{name}" if he else f"Events in {name}"))
    else:
        if row.area in region_pages(session):
            region = REGION_NAMES[row.area]
            out.append(
                (f"/region/{row.area.replace('_', '-')}", f"אירועים {region[1]}" if he else f"Events in {region[2]}")
            )
        pages = genre_counts(session, cfg)
        out += [
            (f"/genre/{g}", f"{genre_label(g, lang)} {'בישראל' if he else 'in Israel'}") for g in genres if g in pages
        ]
        for g in genres:
            holiday = for_genre(session, cfg, lang, g)
            if holiday:
                out += [link for link in holiday[1] if link[0] != "/holidays"]
                break
    return list(dict.fromkeys(out))[:limit]


def breadcrumbs(session: Session, cfg: Settings, lang: str, row: EventRow) -> list[tuple[str, str]]:
    """The event's trail by place and category, without the home page and the event itself:
    Israel: city > first genre in that city; abroad: country > city > first genre in that city."""
    from partylinks.countries import country_name
    from partylinks.seo import abroad_city_subpages, abroad_countries, city_genre_counts, genre_counts, genre_label

    he = lang == "he"
    genres = _genres(row, cfg)
    crumbs: list[tuple[str, str]] = []
    if row.country:
        slug = next((s for s, code in abroad_countries(session).items() if code == row.country), None)
        if slug:
            crumbs.append((country_name(row.country, lang), f"/abroad/{slug}"))
        if world := _abroad_city(session, row):
            crumbs.append((world.name(lang), world.path))
            subs = set(abroad_city_subpages(session, cfg, world))
            g = next((x for x in genres if x in subs), None)
            if g:
                crumbs.append(
                    (f"{genre_label(g, lang)} {world.in_he if he else 'in ' + world.en}", f"{world.path}/{g}")
                )
        return crumbs
    if city := _israel_city(session, cfg, row):
        crumbs.append((city.he if he else city.en, f"/city/{city.key}"))
        here = city_genre_counts(session, cfg).get(city.he, {})
        g = next((x for x in genres if x in here), None)
        if g:
            crumbs.append(
                (f"{genre_label(g, lang)} {'ב' + city.he if he else 'in ' + city.en}", f"/city/{city.key}/{g}")
            )
        return crumbs
    pages = genre_counts(session, cfg)
    g = next((x for x in genres if x in pages), None)
    return [(genre_label(g, lang), f"/genre/{g}")] if g else []


def place_words(row: EventRow, lang: str) -> str:
    """The event's city, and its country when abroad ("פריז, צרפת"): what a title and an answer name."""
    from partylinks.countries import country_name

    if row.country and row.country != "ZZ":
        country = country_name(row.country, lang)
        return f"{row.city}, {country}" if row.city and country not in row.city else row.city or country
    return row.city or ""


def answer(row: EventRow, cfg: Settings, lang: str) -> str:
    """One plain sentence an answer engine can quote: kind, name, place, date and time, price, lineup."""
    from partylinks.seo import _price, _when, genre_label

    he = lang == "he"
    kind = ", ".join(genre_label(g, lang) for g in (row.genres or [])[:2])
    town = place_words(row, lang)
    # "L1 תל אביב", not "L1 תל אביב, תל אביב": a town the venue's name already says is not said again.
    if row.venue_name and row.city and row.city in row.venue_name:
        town = town.removeprefix(row.city).lstrip(", ")
    where = ", ".join(x for x in [row.venue_name, town] if x)
    when, price = _when(row, cfg, lang), _price(row, lang)
    if he:
        text = (
            f"{row.title}"
            + (f" ({kind})" if kind else "")
            + (f" מתקיים ב{where}" if where else "")
            + (f" ב{when}" if when else "")
        )
        text += f". {price}" if price else ""
        text += f". מופיעים: {', '.join(row.lineup[:5])}" if row.lineup else ""
    else:
        text = (
            f"{row.title}"
            + (f" ({kind})" if kind else "")
            + (f" takes place at {where}" if where else "")
            + (f" on {when}" if when else "")
        )
        text += f". {price}" if price else ""
        text += f". Lineup: {', '.join(row.lineup[:5])}" if row.lineup else ""
    return text + "."
