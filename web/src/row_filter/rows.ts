// The home rows as the row filter sees them, and which of them it leaves: shared by the row search in the hero
// and Home's Trending (one cached /events/rails, no request of its own). It only picks rows: how a row draws and
// scrolls stays Home's Rail.
import { useMemo } from "react";
import { create } from "zustand";
import { useRails } from "../api";
import { STRINGS } from "../i18n";
import type { EventSummary } from "../types";
import { useT } from "../ui";
import { haystack, matches, type Haystack } from "./match";

/** The cards of a pool not over yet, as Home's Rail counts them (no end time: 3 hours after the start; a place
 *  without hours at the day's end). Rail draws a row only with 3+. */
function liveEvents(pool: EventSummary[], now = Date.now()): EventSummary[] {
  const over = (e: EventSummary) => (e.end_at ? Date.parse(e.end_at) : Date.parse(e.start_at!) + (e.place ? 24 : 3) * 3600_000);
  return pool.filter((e) => !e.start_at || over(e) > now);
}
const MIN_ROW = 3;

/** A home row: its key, title and line in the page's language, its pool and how many of its cards are still to come. */
export interface RowInfo { key: string; title: string; sub: string; pool: EventSummary[]; live: number }

interface RowFilterState {
  q: string;
  setQ: (q: string) => void;
}
export const useRowFilterStore = create<RowFilterState>()((set) => ({ q: "", setQ: (q) => set({ q }) }));

/** Every home row with a title (a row without one is not drawn), in screen order. */
function useHomeRows(): RowInfo[] {
  const { t, lang } = useT();
  const data = useRails().data;
  const holiday = data?.holiday;
  return useMemo(() => Object.entries(data?.rails ?? {}).flatMap(([key, pool]) => {
    const head: readonly [string, string] | undefined = key === "trending" ? [t.trending, t.trendingSub]
      : key === "holiday" ? (holiday ? [t.holidayRail(holiday[lang]), t.holidayRailSub] : undefined) : t.rails[key];
    return head ? [{ key, title: head[0], sub: head[1], pool, live: liveEvents(pool).length }] : [];
  }), [data, t, holiday, lang]);
}

/** The rows the filter leaves, in screen order; `keys` is null while nothing is filtered (every row shows). */
export function useRowFilter() {
  const rows = useHomeRows();
  const q = useRowFilterStore((s) => s.q);
  const live = useMemo(() => rows.filter((x) => x.live >= MIN_ROW), [rows]);

  // Every row's words: its title and line in both languages and its key ("hip hop" finds hiphop).
  const hays = useMemo(() => {
    const out = new Map<string, Haystack>();
    for (const x of rows) {
      const he = (STRINGS.he.rails as Record<string, readonly string[]>)[x.key] ?? [];
      const en = (STRINGS.en.rails as Record<string, readonly string[]>)[x.key] ?? [];
      out.set(x.key, haystack(x.title, x.sub, ...he, ...en, x.key.replace(/_/g, " ")));
    }
    return out;
  }, [rows]);

  const text = q.trim();
  const byName = useMemo(() => (text ? live.filter((x) => matches(text, hays.get(x.key)!)) : live), [text, live, hays]);
  // No row by that name: the rows whose own events match it (an artist, a venue), the most matches first.
  const byEvents = useMemo(() => {
    if (text.length < 2 || byName.length) return [];
    return live
      .map((x) => ({ x, n: liveEvents(x.pool).filter((e) => matches(text, haystack(e.title, e.venue_name ?? "", e.city ?? ""))).length }))
      .filter((m) => m.n > 0)
      .sort((a, b) => b.n - a.n)
      .map((m) => m.x);
  }, [text, byName.length, live]);
  const shown = byName.length || !text ? byName : byEvents;
  const filtered = !!text;
  const keys = useMemo(() => (filtered ? new Set(shown.map((x) => x.key)) : null), [filtered, shown]);
  return { live, shown, keys, text, filtered, noName: filtered && !byName.length, byEvents: byEvents.length };
}
