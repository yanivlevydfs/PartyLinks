"""Blog / magazine: evergreen guides that rank for what people search ("מסיבות חנוכה", "חיי לילה בתל
אביב") and keep themselves fresh with live event lists from the listings.

Posts are files in ``content/blog/<slug>.html``: a YAML header between ``---`` lines, then an HTML
body. A ``<!--events genre=techno when=weekend city=tel-aviv limit=6-->`` comment in the body is a
live list of matching upcoming events (venue=, artist=, free=true also work; abroad: country=DE place=Berlin). Posts dated in the
future or marked ``draft: true`` stay hidden until their date; one with ``expires: <date>`` (a holiday,
a month's roundup) disappears on that date, like a past event.

The English version of a post is ``content/blog/en/<slug>.html``: the same shape, with only ``title``,
``description`` and ``faq`` in its header (date, category and the rest come from the Hebrew file).
English readers get it with ``?lang=en``; a post without one stays in Hebrew.

Served three ways: server-rendered pages for crawlers (``/blog``, ``/blog/category/<key>``,
``/blog/<slug>``), JSON for the React site (``/posts``, ``/posts/<slug>``) and an RSS feed.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from datetime import date, datetime, timedelta
from email.utils import format_datetime
from functools import lru_cache
from html import escape, unescape
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import yaml
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ValidationError
from sqlalchemy import ColumnElement

from partylinks import seo
from partylinks.config import Settings, get_settings
from partylinks.db import EventRow, lineup_contains

log = logging.getLogger(__name__)

CONTENT_DIR = Path(__file__).resolve().parents[2] / "content" / "blog"
CATEGORIES = {  # key -> (Hebrew, English)
    "guides": ("מדריכים", "Guides"),
    "holidays": ("חגים ומועדים", "Holidays"),
    "cities": ("ערים ושכונות", "Cities"),
    "music": ("מוזיקה וז׳אנרים", "Music"),
    "tips": ("טיפים", "Tips"),
}
EMBED = re.compile(r"<!--\s*events\b(.*?)-->", re.DOTALL)
# <!--until 2027-01-01-->...<!--/until-->: text about a dated thing (a festival, a holiday) that leaves the post that day.
UNTIL = re.compile(r"<!--\s*until\s+(\d{4}-\d{2}-\d{2})\s*-->(.*?)<!--\s*/until\s*-->", re.DOTALL)
H2 = re.compile(r"<h2>(.*?)</h2>", re.DOTALL)


class Faq(BaseModel):
    q: str
    a: str


class Post(BaseModel):
    slug: str
    title: str
    description: str
    date: date
    updated: date | None = None
    expires: date | None = None
    category: str = "guides"
    image: str | None = None
    author: str | None = None
    keywords: list[str] = []  # what people search for it ("מסיבות סילבסטר 2026"): JSON-LD keywords
    draft: bool = False
    faq: list[Faq] = []
    body: str = ""
    lang: str = "he"  # "en" when the English version was loaded

    @property
    def modified(self) -> date:
        return self.updated or self.date

    @property
    def read_minutes(self) -> int:
        words = len(re.sub(r"<[^>]+>", " ", EMBED.sub(" ", self.body)).split())
        return max(1, round(words / get_settings().blog.words_per_minute))


# --------------------------------------------------------------------------- loading
def _split(path: Path) -> tuple[dict[str, Any], str]:
    text = path.read_text(encoding="utf-8")
    _, header, body = text.split("---", 2) if text.startswith("---") else ("", "", text)
    return yaml.safe_load(header) or {}, body.strip()


def _parse(path: Path, lang: str = "he") -> Post | None:
    try:
        header, body = _split(path)
        post = Post(slug=path.stem, body=body, **header)
    except (yaml.YAMLError, ValidationError, TypeError) as exc:
        log.warning("blog post %s skipped: %s", path.name, exc)
        return None
    if post.category not in CATEGORIES:
        log.warning("blog post %s: unknown category %r", path.name, post.category)
        post.category = "guides"
    english = path.parent / "en" / path.name
    if lang == "en" and english.is_file():
        try:
            header, body = _split(english)
            post = Post(**(post.model_dump() | header | {"body": body, "lang": "en"}))
        except (yaml.YAMLError, ValidationError, TypeError) as exc:
            log.warning("blog post en/%s skipped, Hebrew shown: %s", path.name, exc)
    post.body = _anchor_headings(post.body)
    return post


@lru_cache(maxsize=4096)
def _parse_at(path: Path, mtimes: tuple[float, ...], lang: str) -> Post | None:
    # Parsing every post on each request took ~1 s for 51 posts; an edited file (or its English
    # translation) has a new mtime, so it is parsed again.
    return _parse(path, lang)


def _mtimes(path: Path) -> tuple[float, ...]:
    return tuple(f.stat().st_mtime for f in (path, path.parent / "en" / path.name) if f.is_file())


def load_posts(cfg: Settings, content: Path | None = None, lang: str = "he") -> list[Post]:
    """Published posts, newest first, in English where translated when ``lang`` is "en"."""
    today = datetime.now(ZoneInfo(cfg.timezone)).date()
    folder = content or CONTENT_DIR
    found = [_parse_at(f, _mtimes(f), lang) for f in sorted(folder.glob("*.html"))]
    found += [_weekly(f, lang, today) for f in sorted((folder / "weekly").glob("*.html"))]
    posts = [p for p in found if p and not p.draft and p.date <= today and not (p.expires and p.expires <= today)]
    return sorted((_dated(p, today) for p in posts), key=lambda p: (p.date, p.slug), reverse=True)


def _dated(post: Post, today: date) -> Post:
    """The post with its ``<!--until-->`` passages that are over taken out (the cached parse is left as is)."""
    if "until" not in post.body:
        return post
    body = UNTIL.sub(lambda m: m[2] if today < date.fromisoformat(m[1]) else "", post.body)
    return post.model_copy(update={"body": body})


def _weekly(path: Path, lang: str, today: date) -> Post | None:
    """A post in ``weekly/`` is this week's (Sunday to Saturday): dated its Sunday, so it is the newest post every
    week, with {from} / {to} (15.11) and {from_iso} / {to_iso} (2026-11-15, for embeds' from= / to=) filled in."""
    if (post := _parse_at(path, _mtimes(path), lang)) is None:
        return None
    start = today - timedelta(days=(today.weekday() + 1) % 7)
    end = start + timedelta(days=6)
    marks = {"{from}": f"{start:%d.%m}", "{to}": f"{end:%d.%m}", "{from_iso}": start.isoformat(), "{to_iso}": end.isoformat()}

    def fill(text: str) -> str:
        for mark, value in marks.items():
            text = text.replace(mark, value)
        return text

    return post.model_copy(update={
        "title": fill(post.title), "description": fill(post.description), "body": fill(post.body), "date": start,
        "updated": None, "faq": [Faq(q=fill(f.q), a=fill(f.a)) for f in post.faq],
    })  # fmt: skip


def _anchor_id(text: str) -> str:
    return re.sub(r"[^\w]+", "-", unescape(re.sub(r"<[^>]+>", "", text)).strip().lower()).strip("-")


def _anchor_headings(body: str) -> str:
    """<h2> gets an id, so the table of contents (and search sitelinks) can jump to it."""
    return H2.sub(lambda m: f'<h2 id="{escape(_anchor_id(m[1]))}">{m[1]}</h2>', body)


def toc(post: Post) -> list[dict[str, str]]:
    return [{"id": m[1], "title": unescape(re.sub(r"<[^>]+>", "", m[2]))}
            for m in re.finditer(r'<h2 id="([^"]*)">(.*?)</h2>', post.body, re.DOTALL)]  # fmt: skip


# --------------------------------------------------------------------------- live event embeds
def embed_params(raw: str, cfg: Settings) -> dict[str, str]:
    """Embed attributes -> the same query the React grid sends to /events."""
    args = {k: v.strip('"') for k, v in re.findall(r'(\w+)=("[^"]*"|\S+)', raw)}
    limit = args.get("limit", "")
    params = {"page_size": str(min(int(limit), cfg.blog.embed_max) if limit.isdigit() else cfg.blog.embed_default)}
    if "genre" in args:
        params["genre"] = args["genre"]
    if args.get("when") == "tonight":
        params["date"] = datetime.now(ZoneInfo(cfg.timezone)).date().isoformat()
    elif args.get("when") == "weekend":
        params["weekend"] = "true"
    # A month's roundup: from= / to= (YYYY-MM-DD, local days, both included).
    for key, param, clock in (("from", "date_from", "00:00:00"), ("to", "date_to", "23:59:59")):
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", args.get(key, "")):
            params[param] = f"{args[key]}T{clock}"
    city = next((c for c in cfg.enrichment.cities if c.key == args.get("city")), None)
    if city:
        params["city"] = city.he
    # Abroad: country=DE (ISO code), place=Berlin (the city as the abroad pages name it).
    if re.fullmatch(r"[A-Za-z]{2}", args.get("country", "")):
        params |= {"abroad": "true", "country": args["country"].upper()}
        if args.get("place"):
            params["city"] = args["place"]
    for key in ("venue", "artist"):
        if args.get(key):
            params[key] = args[key]
    if args.get("free") == "true":
        params["free_entry"] = "true"
    return params


def _embed_rows(session: Any, params: dict[str, str], cfg: Settings) -> list[EventRow]:
    where: list[ColumnElement[bool]] = []
    if "genre" in params:
        where.append(seo._genre_filter(params["genre"], cfg))
    if "date" in params:
        where += seo._when_where("tonight", cfg)
    if "weekend" in params:
        where += seo._when_where("weekend", cfg)
    if "date_from" in params:
        where.append(EventRow.local_date >= date.fromisoformat(params["date_from"][:10]))
    if "date_to" in params:
        where.append(EventRow.local_date <= date.fromisoformat(params["date_to"][:10]))
    if "country" in params:
        where.append(EventRow.country == params["country"])
    if "city" in params:
        where.append(EventRow.city == params["city"])
    if "venue" in params:
        where.append(seo.like_contains(EventRow.venue_name, params["venue"]))
    if "artist" in params:
        where.append(lineup_contains(params["artist"]))
    if "free_entry" in params:
        where.append(EventRow.has_free_entry.is_(True))
    return seo._upcoming(session, *where, limit=int(params["page_size"]), abroad="country" in params)


def blocks(post: Post, cfg: Settings, session: Any = None) -> list[dict[str, Any]]:
    """The body split into HTML chunks and live event lists, for the React page. With a session, each list also
    says how many cards it shows now ("shown"): the page holds that many card places while the list loads, and
    none for a list that is empty (its placeholder cards then vanished and the article jumped up)."""
    out: list[dict[str, Any]] = []
    last = 0
    for m in EMBED.finditer(post.body):
        out.append({"html": post.body[last : m.start()]})
        params = embed_params(m[1], cfg)
        block: dict[str, Any] = {"events": params}
        if session is not None:
            block["shown"] = len(_embed_rows(session, params, cfg))
        out.append(block)
        last = m.end()
    out.append({"html": post.body[last:]})
    return [b for b in out if b.get("events") or b.get("html", "").strip()]


# A post's picture from its live list: one events query per post (~0.2 s each, 7-20 s for the magazine's list
# built cold, which a visitor after a quiet hour waited for). Kept per list, Hebrew and English alike, and once
# older than blog.image_refresh_minutes served as is while a background thread looks again.
_IMAGES: dict[str, tuple[float, str | None]] = {}
_IMAGES_LOCK = threading.Lock()
_IMAGES_REFRESHING: set[str] = set()


def _cover_of(session: Any, embed: str, cfg: Settings) -> str | None:
    rows = _embed_rows(session, embed_params(embed, cfg) | {"page_size": "1"}, cfg)
    return seo._cover(cfg, rows[0]) if rows else None


def _refresh_image(db: Any, embed: str, cfg: Settings) -> None:
    with _IMAGES_LOCK:
        if embed in _IMAGES_REFRESHING:
            return
        _IMAGES_REFRESHING.add(embed)

    def run() -> None:
        try:
            with db.session(write=False) as session:
                _IMAGES[embed] = (time.monotonic(), _cover_of(session, embed, cfg))
        except Exception:  # the old picture stays
            log.exception("blog image refresh failed for %s", embed)
        finally:
            with _IMAGES_LOCK:
                _IMAGES_REFRESHING.discard(embed)

    threading.Thread(target=run, name="blog-image", daemon=True).start()


def _image(session: Any, post: Post, cfg: Settings, db: Any = None) -> str | None:
    """The post's own image, else the artwork of the first event in its first live list. ``db``: a stale
    picture is refreshed in the background (without it, kept until a caller with one comes)."""
    if post.image:
        return post.image if post.image.startswith("http") else cfg.site.base_url + post.image
    first = EMBED.search(post.body)
    if not first:
        return None
    embed = " ".join(first[1].split())
    if (hit := _IMAGES.get(embed)) is None:
        url = _cover_of(session, embed, cfg)
        _IMAGES[embed] = (time.monotonic(), url)
        return url
    if db is not None and time.monotonic() - hit[0] > cfg.blog.image_refresh_minutes * 60:
        _refresh_image(db, embed, cfg)
    return hit[1]


# --------------------------------------------------------------------------- JSON for the site
def _cat(key: str) -> dict[str, str]:
    he, en = CATEGORIES[key]
    return {"key": key, "he": he, "en": en}


def summary(session: Any, post: Post, cfg: Settings, db: Any = None) -> dict[str, Any]:
    return {
        "slug": post.slug, "title": post.title, "description": post.description, "date": post.date,
        "updated": post.modified, "category": _cat(post.category), "image": _image(session, post, cfg, db),
        "read_minutes": post.read_minutes, "lang": post.lang,
    }  # fmt: skip


def related(posts: list[Post], post: Post) -> list[Post]:
    """Same category first, then the newest of the rest (blog.related of them)."""
    others = [p for p in posts if p.slug != post.slug]
    return sorted(others, key=lambda p: p.category != post.category)[: get_settings().blog.related]


# --------------------------------------------------------------------------- server-rendered pages
def _path(post: Post) -> str:
    return f"/blog/{post.slug}"


def _href(path: str, lang: str) -> str:
    return path + ("?lang=en" if lang == "en" else "")


def _posts_html(posts: list[Post]) -> str:
    return "<ul>" + "".join(
        f'<li><a href="{_href(_path(p), p.lang)}">{escape(p.title)}</a> · {p.date:%d/%m/%Y} · {escape(p.description)}</li>' for p in posts
    ) + "</ul>"


def _blog_ld(cfg: Settings, posts: list[Post], name: str, path: str, lang: str) -> dict[str, Any]:
    return {
        "@context": "https://schema.org",
        "@type": "Blog",
        "name": name,
        "url": seo._url(cfg, path, lang),
        "inLanguage": lang,
        "publisher": {"@id": cfg.site.base_url + "/#org"},
        "blogPost": [
            {"@type": "BlogPosting", "headline": p.title, "url": seo._url(cfg, _path(p), p.lang), "datePublished": p.date.isoformat()}
            for p in posts
        ],
    }


def _title(lang: str) -> str:
    return "המגזין של SPOTX: מדריכים לחיי הלילה" if lang == "he" else "SPOTX magazine: nightlife guides"


def _desc(lang: str) -> str:
    return (
        "מדריכים, טיפים והמלצות לחיי הלילה בישראל: מסיבות חגים, שכונות בילוי, ז׳אנרים וחיסכון בכרטיסים, עם אירועים שמתעדכנים כל הזמן."
        if lang == "he"
        else "Guides and tips for nightlife in Israel: holiday parties, neighborhoods, genres and saving on tickets, with live event lists."
    )


def index_page(session: Any, cfg: Settings, lang: str, category: str | None = None) -> seo.Page | None:
    posts = load_posts(cfg, lang=lang)
    title, path = _title(lang), "/blog"
    crumbs = [(title, path)]
    if category:
        if category not in CATEGORIES:
            return None
        posts = [p for p in posts if p.category == category]
        name = CATEGORIES[category][0 if lang == "he" else 1]
        title, path = f"{name} · {title}", f"/blog/category/{category}"
        crumbs.append((name, path))
    cats = "".join(
        f'<li><a href="{_href(f"/blog/category/{k}", lang)}">{escape(v[0 if lang == "he" else 1])}</a></li>' for k, v in CATEGORIES.items()
    )
    return seo.Page(
        title=f"{title} · {cfg.site.name}",
        description=_desc(lang),
        path=path,
        lang=lang,
        jsonld=[_blog_ld(cfg, posts, title, path, lang), seo._breadcrumbs(cfg, lang, *crumbs)],
        body=f"<h1>{escape(title)}</h1><p>{escape(_desc(lang))}</p><nav><ul>{cats}</ul></nav>" + _posts_html(posts),
        noindex=not posts,
    )


def post_page(session: Any, cfg: Settings, lang: str, slug: str) -> seo.Page | None:
    posts = load_posts(cfg, lang=lang)
    post = next((p for p in posts if p.slug == slug), None)
    if post is None:
        return None
    he = post.lang == "he"
    path, url = _path(post), seo._url(cfg, _path(post), post.lang)
    image = _image(session, post, cfg)
    category = CATEGORIES[post.category][0 if he else 1]
    body = post.body
    embedded: list[EventRow] = []
    for m in reversed(list(EMBED.finditer(body))):
        rows = _embed_rows(session, embed_params(m[1], cfg), cfg)
        embedded = rows + embedded
        body = body[: m.start()] + seo._event_list_html(rows, cfg, post.lang) + body[m.end() :]
    article = {
        "@context": "https://schema.org",
        "@type": "BlogPosting",
        "@id": url + "#article",
        "headline": post.title,
        "description": post.description,
        "url": url,
        "mainEntityOfPage": url,
        "datePublished": post.date.isoformat(),
        "dateModified": post.modified.isoformat(),
        "inLanguage": post.lang,
        "articleSection": category,
        "wordCount": post.read_minutes * cfg.blog.words_per_minute,
        "image": [image] if image else None,
        "author": {"@type": "Organization", "name": post.author or cfg.site.name, "url": cfg.site.base_url + "/"},
        "publisher": {"@id": cfg.site.base_url + "/#org"},
        "isPartOf": {"@type": "Blog", "@id": cfg.site.base_url + "/blog#blog", "name": _title(post.lang)},
        "keywords": ", ".join(post.keywords) or None,
        "isAccessibleForFree": True,
        # Voice assistants read the headline and the answer-first lede aloud.
        "speakable": {"@type": "SpeakableSpecification", "cssSelector": ["article h1", "article .lede"]},
        # The same post as Markdown, for AI assistants (llms.txt links it too).
        "encoding": {"@type": "MediaObject", "encodingFormat": "text/markdown", "contentUrl": seo._url(cfg, _md_path(post), post.lang)},
    }
    jsonld: list[dict[str, Any]] = [
        {k: v for k, v in article.items() if v is not None},
        seo._breadcrumbs(cfg, post.lang, (_title(post.lang), "/blog"), (category, f"/blog/category/{post.category}"), (post.title, path)),
    ]
    if embedded:
        jsonld.append(seo._item_list(embedded[: cfg.seo.list_limit], cfg, post.title))
    faq_html = ""
    if post.faq:
        jsonld.append({
            "@context": "https://schema.org",
            "@type": "FAQPage",
            "mainEntity": [{"@type": "Question", "name": f.q, "acceptedAnswer": {"@type": "Answer", "text": f.a}} for f in post.faq],
        })  # fmt: skip
        faq_html = f"<section><h2>{'שאלות נפוצות' if he else 'FAQ'}</h2>" + "".join(f"<h3>{escape(f.q)}</h3><p>{escape(f.a)}</p>" for f in post.faq) + "</section>"
    more = related(posts, post)
    return seo.Page(
        title=f"{post.title} · {cfg.site.name}",
        description=post.description,
        path=path,
        lang=lang,
        langs=("he", "en") if any((d / "en" / f"{slug}.html").is_file() for d in (CONTENT_DIR, CONTENT_DIR / "weekly")) else ("he",),
        image=image,
        og_type="article",
        jsonld=jsonld,
        markdown=_href(_md_path(post), post.lang),
        body=(
            f'<article lang="{post.lang}" dir="{"rtl" if he else "ltr"}"><h1>{escape(post.title)}</h1>'
            # Answer first: the summary search engines and AI assistants quote, before the story.
            f'<p class="lede">{escape(post.description)}</p>'
            f'<p><a href="{_href(f"/blog/category/{post.category}", post.lang)}">{escape(category)}</a> · '
            f'<time datetime="{post.date.isoformat()}">{post.date:%d/%m/%Y}</time> · '
            + (f'{"עודכן" if he else "Updated"} <time datetime="{post.modified.isoformat()}">{post.modified:%d/%m/%Y}</time> · '
               if post.modified != post.date else "")
            + f"{post.read_minutes} {'דקות קריאה' if he else 'min read'}</p>"
            f"{body}{faq_html}</article>"
            + (f"<aside><h2>{'עוד במגזין' if he else 'More from the magazine'}</h2>{_posts_html(more)}</aside>" if more else "")
        ),
    )


def _md_path(post: Post) -> str:
    return f"/blog/{post.slug}.md"


def _markdown_text(html: str, cfg: Settings) -> str:
    """A post's HTML as plain Markdown: headings, list items, bold, absolute links, paragraphs."""

    def link(m: re.Match[str]) -> str:
        href = m[1] if m[1].startswith("http") else cfg.site.base_url + m[1]
        return f"[{m[2]}]({href})"

    md = re.sub(r'<a [^>]*href="([^"]*)"[^>]*>(.*?)</a>', link, html, flags=re.DOTALL)
    md = re.sub(r"<h2[^>]*>(.*?)</h2>", r"\n\n## \1\n\n", md, flags=re.DOTALL)
    md = re.sub(r"<h3[^>]*>(.*?)</h3>", r"\n\n### \1\n\n", md, flags=re.DOTALL)
    md = re.sub(r"<li[^>]*>(.*?)</li>", lambda m: "\n- " + " ".join(m[1].split()), md, flags=re.DOTALL)
    md = re.sub(r"</?(?:strong|b)>", "**", md)
    md = re.sub(r"</?(?:em|i)>", "*", md)
    md = re.sub(r"</p>|<br\s*/?>", "\n\n", md)
    md = unescape(re.sub(r"<[^>]+>", "", md))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(line.strip() for line in md.splitlines())).strip()


def post_markdown(session: Any, cfg: Settings, lang: str, slug: str) -> str | None:
    """The post as Markdown for AI assistants (llms.txt links here), its live lists written out as events."""
    post = next((p for p in load_posts(cfg, lang=lang) if p.slug == slug), None)
    if post is None:
        return None
    he = post.lang == "he"
    parts: list[str] = []
    last = 0
    for m in EMBED.finditer(post.body):
        parts.append(_markdown_text(post.body[last : m.start()], cfg))
        rows = _embed_rows(session, embed_params(m[1], cfg), cfg)
        parts.append("\n".join(
            f"- [{r.title}]({cfg.site.base_url}{seo.event_path(r)}) · {seo._summary(r, cfg, post.lang)}" for r in rows
        ))  # fmt: skip
        last = m.end()
    parts.append(_markdown_text(post.body[last:], cfg))
    meta = (f"{'פורסם' if he else 'Published'}: {post.date.isoformat()} · {'עודכן' if he else 'Updated'}: "
            f"{post.modified.isoformat()} · {CATEGORIES[post.category][0 if he else 1]} · "
            f"{seo._url(cfg, _path(post), post.lang)}")  # fmt: skip
    faq = [f"### {f.q}\n\n{f.a}" for f in post.faq]
    blocks_ = [f"# {post.title}", f"> {post.description}", meta, *(p for p in parts if p.strip())]
    if faq:
        blocks_ += [f"## {'שאלות נפוצות' if he else 'FAQ'}", *faq]
    return "\n\n".join(blocks_) + "\n"


def rss(cfg: Settings) -> str:
    def item(p: Post) -> str:
        when = datetime.combine(p.date, datetime.min.time(), ZoneInfo(cfg.timezone))
        url = escape(seo._url(cfg, _path(p)))
        return (f"<item><title>{escape(p.title)}</title><link>{url}</link><guid>{url}</guid>"
                f"<pubDate>{format_datetime(when)}</pubDate><category>{escape(CATEGORIES[p.category][0])}</category>"
                f"<description>{escape(p.description)}</description></item>")  # fmt: skip

    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n<rss version="2.0"><channel>'
        f"<title>{escape(_title('he'))}</title><link>{cfg.site.base_url}/blog</link>"
        f"<description>{escape(_desc('he'))}</description><language>he</language>"
        + "".join(item(p) for p in load_posts(cfg))
        + "</channel></rss>\n"
    )


# --------------------------------------------------------------------------- routes
def register(app: FastAPI, page: Any) -> None:
    """``page(request, build)`` is seo's server-render helper (None when the site isn't built)."""

    def cfg(request: Request) -> Settings:
        return request.app.state.settings

    def cached(request: Request, build: Any) -> Response:
        # Same response cache as the event endpoints (api._cached): each post's summary queries its
        # events, so /posts built fresh took ~4 s; now built once and refreshed in the background.
        def body() -> bytes:
            with request.app.state.db.session(write=False) as session:
                return json.dumps(jsonable_encoder(build(session)), ensure_ascii=False).encode()

        cache = request.app.state.response_cache
        return Response(cache.get((request.url.path, request.url.query), body)[0], media_type="application/json")

    @app.get("/posts", tags=["blog"])
    def list_posts(request: Request, category: str | None = None, lang: str = "he") -> Response:
        posts = load_posts(cfg(request), lang=lang)
        counts = {k: sum(p.category == k for p in posts) for k in CATEGORIES}
        shown = [p for p in posts if not category or p.category == category]
        return cached(request, lambda session: {
            "categories": [_cat(k) | {"posts": n} for k, n in counts.items() if n],
            "items": [summary(session, p, cfg(request), request.app.state.db) for p in shown],
        })  # fmt: skip

    @app.get("/posts/{slug}", tags=["blog"])
    def get_post(slug: str, request: Request, lang: str = "he") -> Response:
        posts = load_posts(cfg(request), lang=lang)
        post = next((p for p in posts if p.slug == slug), None)
        if post is None:
            raise HTTPException(404, "post not found")
        return cached(request, lambda session: summary(session, post, cfg(request), request.app.state.db) | {
            "blocks": blocks(post, cfg(request), session),
            "toc": toc(post),
            "faq": [f.model_dump() for f in post.faq],
            "related": [summary(session, p, cfg(request), request.app.state.db) for p in related(posts, post)],
        })  # fmt: skip

    @app.get("/blog/rss.xml", include_in_schema=False)
    def feed(request: Request) -> Response:
        return Response(rss(cfg(request)), media_type="application/rss+xml")

    @app.get("/blog/{slug}.md", include_in_schema=False)
    def post_md(slug: str, request: Request, lang: str = "he") -> Response:
        """The post as Markdown, for AI assistants and LLM crawlers (llms.txt, <link rel=alternate>)."""

        def body() -> bytes:
            with request.app.state.db.session(write=False) as session:
                text = post_markdown(session, cfg(request), lang, slug)
            if text is None:
                raise HTTPException(404, "post not found")
            return text.encode()

        # Not the request's own key: api.CachedPages serves those before routing, as JSON.
        text = request.app.state.response_cache.get(("text:" + request.url.path, request.url.query), body)[0]
        return Response(text, media_type="text/markdown; charset=utf-8")

    if page is None:
        return

    @app.get("/blog", include_in_schema=False)
    def blog_index(request: Request) -> Response:
        return page(request, index_page)

    @app.get("/blog/category/{key}", include_in_schema=False)
    def blog_category(key: str, request: Request) -> Response:
        return page(request, lambda s, c, lang: index_page(s, c, lang, key))

    @app.get("/blog/{slug}", include_in_schema=False)
    def blog_post(slug: str, request: Request) -> Response:
        return page(request, lambda s, c, lang: post_page(s, c, lang, slug))
