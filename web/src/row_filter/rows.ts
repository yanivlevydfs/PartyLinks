// The home rows as the row filter sees them, and which of them it leaves: shared by the search box in the hero,
// the theme chips and the rows themselves (one cached /events/rails, no request of its own).
import { useMemo } from "react";
import { create } from "zustand";
import { useRails, type RailTheme } from "../api";
import { STRINGS } from "../i18n";
import type { EventSummary } from "../types";
import { useT } from "../ui";
import { haystack, matches, type Haystack } from "./match";

/** The cards of a pool not over yet (no end time: 3 hours after the start, the server's
 *  retention.assumed_duration_hours; a place without hours at the day's end): a row shows only with 3+. */
export function liveEvents(pool: EventSummary[], now = Date.now()): EventSummary[] {
  const over = (e: EventSummary) => (e.end_at ? Date.parse(e.end_at) : Date.parse(e.start_at!) + (e.place ? 24 : 3) * 3600_000);
  return pool.filter((e) => !e.start_at || over(e) > now);
}
export const MIN_ROW = 3;

/** The row's id on the page, for the jump list. */
export const rowAnchor = (key: string) => `row-${key}`;

/** A home row: its key, title and line in the page's language, its pool and how many of its cards are still to come. */
export interface RowInfo { key: string; title: string; sub: string; pool: EventSummary[]; live: number }

const KEPT = "rowFilter";
function keptThemes(): string[] {
  try {
    const kept = JSON.parse(localStorage.getItem(KEPT) ?? "null") as { themes?: unknown } | null;
    return Array.isArray(kept?.themes) ? kept.themes.filter((x): x is string => typeof x === "string") : [];
  } catch { return []; }
}

interface RowFilterState {
  q: string;
  themes: string[]; // remembered on this device
  jump: boolean; // the jump list is open
  setJump: (jump: boolean) => void;
  setQ: (q: string) => void;
  toggle: (theme: string) => void;
  clear: () => void;
}
export const useRowFilterStore = create<RowFilterState>()((set, get) => {
  const keep = (themes: string[]) => {
    try { localStorage.setItem(KEPT, JSON.stringify({ themes })); } catch { /* blocked: not remembered */ }
  };
  return {
    q: "",
    themes: keptThemes(),
    jump: false,
    setJump: (jump) => set({ jump }),
    setQ: (q) => set({ q }),
    toggle: (theme) => {
      const cur = get().themes;
      const themes = cur.includes(theme) ? cur.filter((k) => k !== theme) : [...cur, theme];
      keep(themes);
      set({ themes });
    },
    clear: () => { keep([]); set({ q: "", themes: [] }); },
  };
});

/** Every home row with a title (a row without one is not shown), in screen order. */
export function useHomeRows(limit?: number): { rows: RowInfo[]; pending: boolean; themes?: RailTheme[]; rowThemes?: Record<string, string[]>; art: Record<string, string> } {
  const { t, lang } = useT();
  const q = useRails();
  const holiday = q.data?.holiday;
  const rows = useMemo(() => Object.entries(q.data?.rails ?? {}).slice(0, limit).flatMap(([key, pool]) => {
    const head: readonly [string, string] | undefined = key === "trending" ? [t.trending, t.trendingSub]
      : key === "holiday" ? (holiday ? [t.holidayRail(holiday[lang]), t.holidayRailSub] : undefined) : t.rails[key];
    return head ? [{ key, title: head[0], sub: head[1], pool, live: liveEvents(pool).length }] : [];
  }), [q.data, limit, t, holiday, lang]);
  // A response from before the themes (a cache kept across a deploy, a copy kept in this browser) has none:
  // no chips then, every row shown, until the rebuilt response arrives.
  return { rows, pending: q.isPending, themes: q.data?.themes ?? undefined, rowThemes: q.data?.row_themes ?? undefined, art: q.data?.art ?? {} };
}

/** The rows the filter leaves (all of them, unfiltered), the themes to offer with their row counts, and why. */
export function useRowFilter() {
  const { rows, themes, rowThemes } = useHomeRows();
  const { q, themes: picked } = useRowFilterStore();
  const live = useMemo(() => rows.filter((x) => x.live >= MIN_ROW), [rows]);
  const used = useMemo(() => (themes ?? [])
    .map((t) => ({ ...t, rows: live.filter((x) => rowThemes?.[x.key]?.includes(t.key)).length }))
    .filter((t) => t.rows > 0), [themes, live, rowThemes]);
  // A theme kept from an earlier visit that no row has today is not applied: the page would look empty.
  const active = picked.filter((k) => used.some((t) => t.key === k));
  const activeKey = active.join();

  // Every row's words: its title and line in both languages, its themes' names and extra words.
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

  const text = q.trim();
  const inThemes = useMemo(
    () => (activeKey ? live.filter((x) => activeKey.split(",").some((k) => rowThemes?.[x.key]?.includes(k))) : live),
    [activeKey, live, rowThemes],
  );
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
  const keys = useMemo(() => new Set(shown.map((x) => x.key)), [shown]);
  return { live, shown, keys, used, active, text,
    noName: !!text && !byName.length, byEvents: byEvents.length, filtered: active.length > 0 || !!text };
}
