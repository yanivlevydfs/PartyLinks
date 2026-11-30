"""Each home row's themes for the home page's row filter (home_rails.themes, web/src/row_filter): from the row's
own ``theme`` list, else its genres (and their sub-genres), its settings (``flags``) and the theme's ``rows``."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

    from partylinks.config import EnrichmentSettings
    from partylinks.home_rails.config import HomeRail, HomeRailsSettings


def _flagged(row: HomeRail, flag: str) -> bool:
    return bool(getattr(row, flag))  # set: true, a number, a non-empty list


def row_themes(cfg: HomeRailsSettings, enrichment: EnrichmentSettings, keys: Iterable[str]) -> dict[str, list[str]]:
    """{row key: its theme keys, in chip order} for these rows (configured ones and the smart rows); a row
    in no theme is left out. A configured row's genres match a theme's when one of either side's sub-genres
    is the other's: a "trance" row is in the parties theme (g_parties -> electronic -> trance)."""
    specs = {r.key: r for r in cfg.rows}
    theme_genres = {t.key: set(enrichment.expand_genres(t.genre)) for t in cfg.themes}
    out: dict[str, list[str]] = {}
    for key in keys:
        row = specs.get(key)
        if row is not None and row.theme:
            found = [t.key for t in cfg.themes if t.key in row.theme]
        else:
            genres = set(enrichment.expand_genres(row.genre)) if row else set()
            found = [
                t.key
                for t in cfg.themes
                if key in t.rows
                or (row is not None and (genres & theme_genres[t.key] or any(_flagged(row, f) for f in t.flags)))
            ]
        if found:
            out[key] = found
    return out
