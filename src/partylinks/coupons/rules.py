"""What a coupon may be, its key, and when the crowd's votes hide it. Pure functions: no database here."""

from __future__ import annotations

import hashlib
import hmac
import re
import unicodedata

from sqlalchemy import ColumnElement, and_, not_

from partylinks.coupons.config import CouponsSettings
from partylinks.coupons.models import CouponRow

# The owner's rule (2.12.2026): up to 16 characters: upper and lower case letters (any script: Hebrew codes
# exist), digits and special characters ("Summer-10", "חבר20", "VIP#2026!", "SAVE@20"). No spaces, no control or
# invisible characters (a zero-width space would make a code no one can type).
_CODE = re.compile(r"^[^\s\x00-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff]+$")
_PHONE = re.compile(r"\d{9,}")  # a phone number in the box is not a coupon (spam, a scalper's contact)
_CODE_LINK = re.compile(r"https?:|www\.|t\.me/|wa\.me/", re.IGNORECASE)  # a link is not a code
_LINK = re.compile(r"https?://|www\.|\.(?:com|co\.il|net|org|io|me)\b|t\.me/|wa\.me/|@\w", re.IGNORECASE)
_PHONE_IN_TEXT = re.compile(r"(?:\+?972|0)[\s\-]?5\d(?:[\s\-]?\d){7}")
_SPACE = re.compile(r"\s+")


class CouponError(ValueError):
    """A rejected coupon; ``code`` is the reason the page shows in its own words."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def clean_code(raw: str, cfg: CouponsSettings) -> str:
    """The code as visitors will copy it: trimmed, NFKC (full-width / look-alike digits folded). Raises CouponError."""
    code = unicodedata.normalize("NFKC", raw or "").strip()
    if not cfg.code_min_length <= len(code) <= cfg.code_max_length:
        raise CouponError("code_length")
    if not _CODE.match(code) or _PHONE.search(code) or _CODE_LINK.search(code):
        raise CouponError("code_invalid")
    return code


def code_key(code: str) -> str:
    """The uniqueness key: "Summer10", "SUMMER10" and "summer10" are one coupon."""
    return unicodedata.normalize("NFKC", code).strip().casefold()


def clean_note(raw: str | None, cfg: CouponsSettings) -> str | None:
    """The optional "what it gives" line: one line, no links or phone numbers. Raises CouponError."""
    note = _SPACE.sub(" ", unicodedata.normalize("NFKC", raw or "")).strip()
    if not note:
        return None
    if len(note) > cfg.note_max_length:
        raise CouponError("note_length")
    if _LINK.search(note) or _PHONE_IN_TEXT.search(note) or _PHONE.search(note.replace(" ", "").replace("-", "")):
        raise CouponError("note_invalid")
    return note


def guest_key(ip: str, secret: str) -> str:
    """A guest's address as a keyed hash (HMAC-SHA256 with the session secret, 32 hex): it counts their
    coupons of the day without keeping the address."""
    return hmac.new(secret.encode(), ip.encode(), hashlib.sha256).hexdigest()[:32]


def is_hidden(works: int, fails: int, cfg: CouponsSettings) -> bool:
    """Enough users said it didn't work, and they outnumber those it worked for (see CouponsSettings)."""
    return fails >= cfg.hide_min_fails and fails >= cfg.hide_ratio * works


def hidden_clause(cfg: CouponsSettings) -> ColumnElement[bool]:
    """``is_hidden`` in SQL."""
    return and_(CouponRow.fails >= cfg.hide_min_fails, CouponRow.fails >= cfg.hide_ratio * CouponRow.works)


def shown_clause(cfg: CouponsSettings) -> ColumnElement[bool]:
    return not_(hidden_clause(cfg))
