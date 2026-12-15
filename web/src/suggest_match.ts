// How well a name fits what is typed so far: the search boxes' genres, cities and countries (the server ranks
// artists and venues by the same rules, search.py SuggestIndex).
import { norm } from "./row_filter/match";

const INSIDE_MIN = 4; // shorter text is inside too many unrelated words ("סט" in "מיינסטרים")
const PREFIX_MIN = 3; // a word behind a Hebrew prefix letter ("הבימה" for "בימ")

/** 0: the name starts with the text; 1: one of its words does; 2: a word behind a Hebrew prefix letter;
 *  3: the text is inside a word; null: no match. */
export function suggestRank(typed: string, name: string): number | null {
  const q = norm(typed);
  const n = norm(name);
  if (!q) return null;
  if (n.startsWith(q)) return 0;
  if (` ${n}`.includes(` ${q}`)) return 1;
  if (q.length >= PREFIX_MIN && n.split(" ").some((w) => /^[בלמהו]/.test(w) && w.slice(1).startsWith(q))) return 2;
  return q.length >= INSIDE_MIN && n.includes(q) ? 3 : null;
}

/** The `n` best of a list by any of their names: the closest match first, then the busiest. */
export function bestMatches<T extends { events: number }>(list: T[], typed: string, names: (item: T) => string[], n: number): T[] {
  return list
    .map((item) => ({ item, rank: Math.min(...names(item).map((name) => suggestRank(typed, name) ?? Infinity)) }))
    .filter((x) => x.rank < Infinity)
    .sort((a, b) => a.rank - b.rank || b.item.events - a.item.events)
    .slice(0, n)
    .map((x) => x.item);
}
