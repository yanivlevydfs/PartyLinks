// The home rows as the row filter sees them, and which of them it leaves: shared by the row search in the hero
// and Home's Trending (one cached /events/rails, no request of its own). It only picks rows: how a row draws and
// scrolls stays Home's Rail.
import { useMemo } from "react";
import { create } from "zustand";
import { useRails, type RailTheme } from "../api";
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

/** A home row's id on the page (Home's Trending), for the jump list. */
export const rowAnchor = (key: string) => `homerow-${key}`;

/** A home row: its key, title and line in the page's language, its pool and how many of its cards are still to come. */
export interface RowInfo { key: string; title: string; sub: string; pool: EventSummary[]; live: number }

interface RowFilterState {
  q: string;
  themes: string[]; // the theme chips picked (this visit only: a remembered pick hid rows on the next visit unasked)
  setQ: (q: string) => void;
  toggle: (theme: string) => void;
  clear: () => void;
}
export const useRowFilterStore = create<RowFilterState>()((set) => ({
  q: "",
  themes: [],
  setQ: (q) => set({ q }),
  toggle: (theme) => set((s) => ({ themes: s.themes.includes(theme) ? s.themes.filter((k) => k !== theme) : [...s.themes, theme] })),
  clear: () => set({ q: "", themes: [] }),
}));

/** Every home row with a title (a row without one is not drawn), in screen order. */
function useHomeRows(): { rows: RowInfo[]; themes?: RailTheme[]; rowThemes?: Record<string, string[]>; ready: boolean } {
  const { t, lang } = useT();
  const data = useRails().data;
  const holiday = data?.holiday;
  const rows = useMemo(() => Object.entries(data?.rails ?? {}).flatMap(([key, pool]) => {
    const head: readonly [string, string] | undefined = key === "trending" ? [t.trending, t.trendingSub]
      : key === "holiday" ? (holiday ? [t.holidayRail(holiday[lang]), t.holidayRailSub] : undefined) : t.rails[key];
    return head ? [{ key, title: head[0], sub: head[1], pool, live: liveEvents(pool).length }] : [];
  }), [data, t, holiday, lang]);
  // A response from before the themes (a cache kept across a deploy, a copy kept in this browser) has none:
  // no chips then, every row shown.
  // ready: the rows are here (a copy kept in this browser counts); until then the chips and counts show the loader.
  return { rows, themes: data?.themes ?? undefined, rowThemes: data?.row_themes ?? undefined, ready: !!data };
}

/** The rows the filter leaves, in screen order; `keys` is null while nothing is filtered (every row shows). */
export function useRowFilter() {
  const { rows, themes, rowThemes, ready } = useHomeRows();
  const q = useRowFilterStore((s) => s.q);
  const picked = useRowFilterStore((s) => s.themes);
  const live = useMemo(() => rows.filter((x) => x.live >= MIN_ROW), [rows]);
  // The themes some row on the page has, with how many rows.
  const used = useMemo(() => (themes ?? [])
    .map((t) => ({ ...t, rows: live.filter((x) => rowThemes?.[x.key]?.includes(t.key)).length }))
    .filter((t) => t.rows > 0), [themes, live, rowThemes]);
  const active = useMemo(() => picked.filter((k) => used.some((t) => t.key === k)), [picked, used]);

  // Every row's words: its title and line in both languages, its key ("hip hop" finds hiphop), its themes' names and words.
  const hays = useMemo(() => {
    const byKey = new Map((themes ?? []).map((t) => [t.key, t]));
    const out = new Map<string, Haystack>();
    for (const x of rows) {
      const he = (STRINGS.he.rails as Record<string, readonly string[]>)[x.key] ?? [];
      const en = (STRINGS.en.rails as Record<string, readonly string[]>)[x.key] ?? [];
      const ts = (rowThemes?.[x.key] ?? []).flatMap((k) => { const t = byKey.get(k); return t ? [t.he, t.en, ...t.words] : []; });
      out.set(x.key, haystack(x.title, x.sub, ...he, ...en, x.key.replace(/_/g, " "), ...ts));
    }
    return out;
  }, [rows, themes, rowThemes]);
  // The picked themes leave the rows with any of them; the search looks among those.
  const inThemes = useMemo(
    () => (active.length ? live.filter((x) => active.some((k) => rowThemes?.[x.key]?.includes(k))) : live),
    [active, live, rowThemes],
  );

  const text = q.trim();
  const byName = useMemo(() => (text ? inThemes.filter((x) => matches(text, hays.get(x.key)!)) : inThemes), [text, inThemes, hays]);
  // No row by that name: the rows whose own events match it (an artist, a venue), the most matches first.
  const byEvents = useMemo(() => {
    if (text.length < 2 || byName.length) return [];
    return inThemes
      .map((x) => ({ x, n: liveEvents(x.pool).filter((e) => matches(text, haystack(e.title, e.venue_name ?? "", e.city ?? ""))).length }))
      .filter((m) => m.n > 0)
      .sort((a, b) => b.n - a.n)
      .map((m) => m.x);
  }, [text, byName.length, inThemes]);
  const shown = byName.length || !text ? byName : byEvents;
  const filtered = !!text || active.length > 0;
  const keys = useMemo(() => (filtered ? new Set(shown.map((x) => x.key)) : null), [filtered, shown]);
  return { ready, live, shown, keys, text, filtered, used, active, noName: !!text && !byName.length, byEvents: byEvents.length };
}
