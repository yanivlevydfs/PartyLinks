"""``films:`` in settings.yaml (partylinks.films): the refresh of every listing's film, release date and kids' flag."""

from __future__ import annotations

from pydantic import BaseModel, Field


class FilmsSettings(BaseModel):
    enabled: bool = True
    # The worker's refresh (films.jobs): every this many minutes, the first soon after start. A film listed since
    # joins the new-films rows at the next one.
    refresh_minutes: int = Field(30, ge=5, le=24 * 60)
    # seret.co.il's new-films list (films.seret), read at most once in this many hours; its film pages once each.
    seret: bool = True
    seret_hours: float = Field(6, ge=1)
    seret_list_url: str = "https://www.seret.co.il/movies/newmovies.asp"
    seret_movie_url: str = "https://www.seret.co.il/movies/s_movies.asp?MID={mid}"
    seret_delay_seconds: float = Field(3.0, ge=0)
    # Through the paid static Israeli proxy (http.municipal_proxy, when set): Cloudflare answers Railway's own IP 403
    # (since 11.12.2026; measured 18.12: direct and source_proxy 403, the paid proxy 200). ~120 KB a list, every seret_hours.
    seret_municipal_proxy: bool = True
    timeout_seconds: float = Field(20, gt=0)
    user_agent: str = "Mozilla/5.0 (compatible; SPOTX/1.0; +https://spotx.fun)"
    # Listings older than this (their start) are not read: the coming screenings and today's.
    past_hours: int = Field(24, ge=0)
