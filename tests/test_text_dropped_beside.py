"""A genre only the description names is dropped beside a declared show kind (text_dropped_beside)."""

from __future__ import annotations

from pydantic import HttpUrl

from partylinks.config import Settings
from partylinks.enrichment import Enricher
from partylinks.models import ScrapedEvent

HOCHMAN = "גיא הוכמן קצין חיוך ראשי אחרי שהופיע בפני ראש הממשלה, נמלט מהמונדיאל בקטאר. במופע סטנדאפ אלתורים בשיתוף הקהל"


def _genres(title: str, description: str = "", declared: list[str] | None = None) -> list[str]:
    settings = Settings()
    enricher = Enricher(settings.enrichment, settings.timezone)
    return enricher._detect_genres(
        ScrapedEvent.model_construct(
            source="friendshist",
            source_event_id="1",
            url=HttpUrl("https://example.com/e"),
            title=title,
            description=description,
            source_genres=declared or [],
            event_types=[],
        )
    )


def test_a_stand_up_show_whose_text_names_the_world_cup_is_no_match() -> None:
    genres = _genres("גיא הוכמן במופע בידור", HOCHMAN, ["סטנדאפ FRIENDS"])
    assert "stand_up" in genres and "sports_matches" not in genres


def test_a_game_keeps_its_league_from_the_text() -> None:
    # tiktik declares only "ספורט"; the league is in the text.
    assert "sports_matches" in _genres("שיקגו בולס נגד מילווקי באקס בשיקגו", "משחק NBA בעונה הסדירה", ["ספורט"])
    # the title names it beside a show kind: kept.
    assert "sports_matches" in _genres("ערב סטנדאפ על המונדיאל", "סטנדאפ", ["סטנדאפ"])
