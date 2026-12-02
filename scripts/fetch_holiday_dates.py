"""Fetches the dates of the holidays the Hebrew calendar does not give (Muslim, Mimouna...) and writes
src/partylinks/holiday_dates.json, which search._holiday reads before computing a date. Run once a year (the
Muslim dates are tentative: run again a week before Ramadan / the Eids), from the project root:

    python scripts/fetch_holiday_dates.py

Sources: Google's public "Holidays in Israel" calendar (the en.jewish holiday calendar: Jewish, Israeli,
Christian - Western, Orthodox, Armenian -, Druze and Muslim days, the Muslim ones marked tentative) for the
dates, and Hebcal's Israel calendar (https://www.hebcal.com, CC BY 4.0) to check our own Hebrew-calendar
dates (search._holiday, the memorial days of mourning.core) against it; the Easters we compute (search.easter) are
checked against Google's: the script stops if any disagree.
"""

from __future__ import annotations

import json
import re
import sys
from datetime import date, timedelta
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from partylinks.mourning.core import RULES as MEMORIAL_RULES
from partylinks.search import _holiday, easter

OUT = ROOT / "src/partylinks/holiday_dates.json"
GOOGLE = "https://calendar.google.com/calendar/ical/en.jewish%23holiday%40group.v.calendar.google.com/public/basic.ics"
HEBCAL = "https://www.hebcal.com/hebcal?v=1&cfg=json&maj=on&min=on&mod=on&i=on&year={year}"
# Our key -> (the calendar's day that opens it, the day that ends it): the eve to the last day.
SPANS = {
    "ramadan": ("Ramadan begins", "Eid al-Fitr Eve"),  # the eve of the first fast to the last fast
    "eid_al_fitr": ("Eid al-Fitr Eve", "Eid al-Fitr Holiday"),
    "eid_al_adha": ("Eid al-Adha Eve", "Eid al-Adha Holiday"),
    "mimouna": ("Mimouna Day", "Mimouna Day"),
    "mawlid": ("Prophet's Birthday Eve", "Prophet's Birthday"),  # Mawlid al-Nabi
}
# Google's Easter Sunday titles -> search.easter's ``orthodox``.
EASTERS = {"Catholic/Protestant Easter Sunday": False, "Armenian/Orthodox Easter Sunday": True}
# Hebcal title -> our key, for the cross-check of the dates we compute (their first day).
HEBCAL_CHECK = {"Chanukah: 1 Candle": "hanukkah", "Purim": "purim", "Pesach I": "passover", "Shavuot": "shavuot",
                "Rosh Hashana 5787": "rosh_hashanah", "Rosh Hashana 5788": "rosh_hashanah", "Sukkot I": "sukkot",
                "Lag BaOmer": "lag_baomer", "Tu BiShvat": "tu_bishvat", "Tu B'Av": "tu_bav",
                "Yom HaAtzma'ut": "independence_day", "Shmini Atzeret": "simchat_torah", "Family Day": "family_day",
                "Sigd": "sigd", "Yom Yerushalayim": "jerusalem_day"}  # fmt: skip
# Hebcal title -> the day of mourning / memorial it is (mourning.core.RULES): the very day (7 October itself is a
# Gregorian date, nothing to check).
HEBCAL_MEMORIAL = {"Yom HaShoah": "yom_hashoah", "Yom HaZikaron": "memorial_day", "Tish'a B'Av": "tisha_bav",
                   "Yom Kippur": "yom_kippur", "Swords of Iron War Memorial Day": "oct7_memorial",
                   "Yitzhak Rabin Memorial Day": "rabin_memorial"}  # fmt: skip


def google_days(ics: str) -> list[tuple[date, str]]:
    days = []
    for block in re.findall(r"BEGIN:VEVENT(.*?)END:VEVENT", ics.replace("\r\n ", ""), re.DOTALL):
        start, title = re.search(r"DTSTART;VALUE=DATE:(\d{8})", block), re.search(r"SUMMARY:(.*)", block)
        if start and title:
            d = start.group(1)
            name = re.sub(r"\s*\(tentative\)\s*$", "", title.group(1).strip())
            days.append((date(int(d[:4]), int(d[4:6]), int(d[6:])), name))
    return sorted(days)


def spans(days: list[tuple[date, str]]) -> dict[str, list[list[str]]]:
    """Each holiday's spans: its opening day to the first closing day after it (the last of a run of holiday days)."""
    out: dict[str, list[list[str]]] = {}
    for key, (first, last) in SPANS.items():
        for d, name in days:
            if name != first:
                continue
            ends = [e for e, n in days if n == last and d <= e <= d + timedelta(days=40)]
            if not ends:  # its closing day is past the calendar's end (Ramadan 2031): not a span yet
                continue
            # A run of "... Holiday" days: the last one before the next gap.
            end = ends[0]
            while any(e == end + timedelta(days=1) and n == last for e, n in days):
                end += timedelta(days=1)
            # The Mimouna is the night Passover ends: its parties start the evening before its day.
            opens = d - timedelta(days=1) if key == "mimouna" else d
            out.setdefault(key, []).append([opens.isoformat(), end.isoformat()])
    return out


def check_hebcal(years: list[int]) -> None:
    for year in years:
        items = httpx.get(HEBCAL.format(year=year), timeout=30).json()["items"]
        seen = set()
        for item in items:
            title = item["title"].replace("\u2019", "'")  # Hebcal's curly apostrophe ("Tish\u2019a B\u2019Av")
            day = date.fromisoformat(item["date"][:10])
            if key := HEBCAL_MEMORIAL.get(title):
                if MEMORIAL_RULES[key](year) != day:
                    raise SystemExit(f"{key} {year}: Hebcal {day}, ours {MEMORIAL_RULES[key](year)}")
                seen.add(key)
            key = HEBCAL_CHECK.get(title)
            if not key:
                continue
            start, end = _holiday(year, key)
            if not start <= day <= end:
                raise SystemExit(f"{key} {year}: Hebcal {day}, ours {start}..{end}")
        if missing := sorted(set(HEBCAL_MEMORIAL.values()) - seen):
            raise SystemExit(f"Hebcal {year} lost {', '.join(missing)}: check HEBCAL_MEMORIAL")
    print(f"Hebcal agrees with our Hebrew-calendar dates ({', '.join(map(str, years))})")


def check_google_memorials(days: list[tuple[date, str]]) -> None:
    """The memorial days Hebcal does not list, against Google's calendar."""
    found = [d for d, name in days if name == "Memorial Day for Ethiopian Jews"]
    if not found:
        raise SystemExit("the calendar lost the Ethiopian Jews' memorial day: check its title")
    for d in found:
        if MEMORIAL_RULES["ethiopian_jews_memorial"](d.year) != d:
            raise SystemExit(f"ethiopian_jews_memorial {d.year}: Google {d}, ours {MEMORIAL_RULES['ethiopian_jews_memorial'](d.year)}")
    print(f"Google agrees with our {len(found)} Ethiopian Jews' memorial days")


def check_easter(days: list[tuple[date, str]]) -> None:
    checked = 0
    for d, name in days:
        if name in EASTERS:
            if easter(d.year, orthodox=EASTERS[name]) != d:
                raise SystemExit(f"{name} {d.year}: Google {d}, ours {easter(d.year, orthodox=EASTERS[name])}")
            checked += 1
    if not checked:
        raise SystemExit("the calendar lost its Easters: check EASTERS")
    print(f"Google agrees with our {checked} Easter Sundays")


def main() -> None:
    ics = httpx.get(GOOGLE, timeout=60, follow_redirects=True).text
    days = google_days(ics)
    data = spans(days)
    if not data.get("ramadan") or not data.get("eid_al_adha"):
        raise SystemExit("the calendar lost its Muslim dates: not written")
    check_easter(days)
    check_google_memorials(days)
    years = sorted({d.year for d, _ in days if d >= date.today()})[:3]
    check_hebcal(years)
    payload = {"source": "Google Holidays in Israel calendar; checked against Hebcal", "fetched": date.today().isoformat(),
               "spans": data}  # fmt: skip
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    for key, rows in data.items():
        print(key, rows)


if __name__ == "__main__":
    main()
