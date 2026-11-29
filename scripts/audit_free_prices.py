"""Read-only audit: listings a source shows as free (₪0) while a paid listing of the same event says otherwise.

A "0" is often a site's "no price" (Funzing's own page gives "0" for a ₪330 workshop; guides copy it), and a
free card for a paid event is the worst price error a visitor can meet (29.11.2026). Per source, among
upcoming listed events:

- ``0-only``: every ticket tier is ₪0 and none is named free ("חינם", "חופשי", "free"...);
- ``no-tiers``: no tiers, min price 0;
- ``contra``: of those, how many share a group with a paid listing (another site sells it): the bug count.

Run it inside production (the image has no ``scripts/``, so on stdin; it writes nothing):

    railway ssh --service web -- "PYTHONIOENCODING=utf-8 python - [source ...] [--examples N]" < scripts/audit_free_prices.py

A new source must show ``contra`` 0 (or a stated reason: a free members' tier, an RSVP). See
.claude/skills/new-source/SKILL.md, "Prices".
"""

from __future__ import annotations

import argparse
import sys

from sqlalchemy import text

from partylinks.config import get_settings
from partylinks.db import Database

FREE_WORDS = "(חינם|חופשי|ללא עלות|ללא תשלום|free|gratis)"

COUNTS = text(f"""
with tiers as (
  select e.id, e.source, e.group_id,
         bool_and(coalesce(tt.price, -1) = 0) as all_zero,
         bool_or(tt.name ~* '{FREE_WORDS}') as says_free
  from events e join ticket_tiers tt on tt.event_id = e.id
  where e.start_at > now() and e.is_listed
  group by e.id, e.source, e.group_id
), bare as (
  select e.id, e.source, e.group_id from events e
  where e.start_at > now() and e.is_listed and e.min_price = 0
    and not exists (select 1 from ticket_tiers tt where tt.event_id = e.id)
), zero as (
  select id, source, group_id, 'tiers' as kind from tiers where all_zero and not says_free
  union all select id, source, group_id, 'bare' from bare
), paid as (
  select distinct group_id from events
  where start_at > now() and is_listed and min_price > 0 and not has_free_entry and group_id is not null
)
select z.source,
       count(*) filter (where z.kind = 'tiers') as zero_only,
       count(*) filter (where z.kind = 'bare') as no_tiers,
       count(p.group_id) as contra
from zero z left join paid p on p.group_id = z.group_id
group by z.source
order by contra desc, count(*) desc
""")

EXAMPLES = text(f"""
with zero as (
  select e.id, e.source, e.group_id, e.title, e.url from events e
  where e.start_at > now() and e.is_listed and e.min_price = 0 and e.source = :source
    and not exists (select 1 from ticket_tiers tt where tt.event_id = e.id and tt.name ~* '{FREE_WORDS}')
), paid as (
  select group_id, string_agg(distinct source || ':' || min_price::text, ', ') as sellers from events
  where start_at > now() and is_listed and min_price > 0 and not has_free_entry and group_id is not null
  group by group_id
)
select z.title, p.sellers, z.url from zero z join paid p on p.group_id = z.group_id
order by z.title limit :limit
""")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("sources", nargs="*", help="only these sources (default: every one with a ₪0 listing)")
    parser.add_argument("--examples", type=int, default=5, help="contradicted listings shown per source")
    args = parser.parse_args(argv)
    db = Database(get_settings().database.url)
    with db.session(write=False) as session:
        rows = [r for r in session.execute(COUNTS).all() if not args.sources or r[0] in args.sources]
        print(f"{'source':24} {'0-only':>7} {'no-tiers':>9} {'contra':>7}")
        for source, zero_only, no_tiers, contra in rows:
            print(f"{source:24} {zero_only:7} {no_tiers:9} {contra:7}")
        for source, *_, contra in rows:
            if contra and args.examples:
                print(f"\n{source}: free here, paid elsewhere")
                for title, sellers, url in session.execute(EXAMPLES, {"source": source, "limit": args.examples}):
                    print(f"  {title[:60]} | {sellers} | {url}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
