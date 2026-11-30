import { useEffect, useMemo, useState, type ReactNode } from "react";
import type { RailTheme } from "../api";
import { STRINGS } from "../i18n";
import { DEFAULT_FILTERS, useStore } from "../store";
import type { EventSummary } from "../types";
import { useRowFilterText } from "./i18n";
import { haystack, matches, type Haystack } from "./match";
import "./row_filter.css";

/** A home row as the filter sees it: its key, title in the page's language and its cards still to come. */
export interface RowInfo { key: string; title: string; live: number; pool: EventSummary[] }

/** The cards of a pool not over yet (no end time: 3 hours after the start, the server's
 *  retention.assumed_duration_hours; a place without hours at the day's end): a row shows only with 3+. */
export function liveEvents(pool: EventSummary[], now = Date.now()): EventSummary[] {
  const over = (e: EventSummary) => (e.end_at ? Date.parse(e.end_at) : Date.parse(e.start_at!) + (e.place ? 24 : 3) * 3600_000);
  return pool.filter((e) => !e.start_at || over(e) > now);
}
export const MIN_ROW = 3;

const STORE = "rowFilter";
function loadThemes(): string[] {
  try {
    const kept = JSON.parse(localStorage.getItem(STORE) ?? "null") as { themes?: unknown } | null;
    return Array.isArray(kept?.themes) ? kept.themes.filter((x): x is string => typeof x === "string") : [];
  } catch { return []; }
}
function saveThemes(themes: string[]) {
  try { localStorage.setItem(STORE, JSON.stringify({ themes })); } catch { /* blocked: not remembered */ }
}

/** The row's id on the page, for the jump list. */
export const rowAnchor = (key: string) => `row-${key}`;

/**
 * The home page's row filter (~100 rows of cards): theme chips (multi-select, the rows' themes from the server,
 * home_rails.themes), a row search forgiving of spelling, and a jump list of the rows left. Works on the rows
 * already loaded: no request per keystroke. The themes picked are remembered on this device.
 * Returns the rows to show (in order) and the panel and floating button to draw.
 */
export function useRowFilter(rows: RowInfo[], themes: RailTheme[] | undefined, rowThemes: Record<string, string[]> | undefined) {
  const { r, lang } = useRowFilterText();
  const [picked, setPicked] = useState<string[]>(loadThemes);
  const [q, setQ] = useState("");
  const [open, setOpen] = useState(false);

  const live = useMemo(() => rows.filter((x) => x.live >= MIN_ROW), [rows]);
  const used = useMemo(() => (themes ?? []).filter((t) => live.some((x) => rowThemes?.[x.key]?.includes(t.key))), [themes, live, rowThemes]);
  // A theme the visitor kept that no row has today is not applied (nor shown): the page would look empty.
  const active = picked.filter((k) => used.some((t) => t.key === k));
  const count = (key: string) => live.filter((x) => rowThemes?.[x.key]?.includes(key)).length;

  // Every row's words: its title and line in both languages, its themes' names and extra words.
  const hays = useMemo(() => {
    const byKey = new Map((themes ?? []).map((t) => [t.key, t]));
    const out = new Map<string, Haystack>();
    for (const x of rows) {
      const he = (STRINGS.he.rails as Record<string, [string, string]>)[x.key] ?? [];
      const en = (STRINGS.en.rails as Record<string, [string, string]>)[x.key] ?? [];
      const ts = (rowThemes?.[x.key] ?? []).flatMap((k) => { const t = byKey.get(k); return t ? [t.he, t.en, ...t.words] : []; });
      out.set(x.key, haystack(x.title, ...he, ...en, x.key.replace(/_/g, " "), ...ts));
    }
    return out;
  }, [rows, themes, rowThemes]);

  const text = q.trim();
  const activeKey = active.join();
  const inThemes = useMemo(
    () => (activeKey ? live.filter((x) => activeKey.split(",").some((k) => rowThemes?.[x.key]?.includes(k))) : live),
    [activeKey, live, rowThemes],
  );
  const byName = text ? inThemes.filter((x) => matches(text, hays.get(x.key)!)) : inThemes;
  // No row by that name: the rows whose own events match it (an artist, a venue), the most matches first.
  const byEvents = useMemo(() => {
    if (!text || text.length < 2 || byName.length) return [];
    return inThemes
      .map((x) => ({ x, n: liveEvents(x.pool).filter((e) => matches(text, haystack(e.title, e.venue_name ?? "", e.city ?? ""))).length }))
      .filter((m) => m.n > 0)
      .sort((a, b) => b.n - a.n)
      .map((m) => m.x);
  }, [text, byName.length, inThemes]);
  const shown = byName.length || !text ? byName : byEvents;
  const filtered = active.length > 0 || !!text;

  const pick = (key: string) => {
    const next = active.includes(key) ? active.filter((k) => k !== key) : [...active, key];
    setPicked(next);
    saveThemes(next);
  };
  const clear = () => { setPicked([]); saveThemes([]); setQ(""); };

  // The floating button, once the panel is scrolled away above the screen.
  // A state, not a ref: the panel may first draw after the rows arrive, and the observer must start then.
  const [panel, setPanel] = useState<HTMLElement | null>(null);
  const [away, setAway] = useState(false);
  useEffect(() => {
    if (!panel || typeof IntersectionObserver === "undefined") return;
    const seen = new IntersectionObserver(([e]) => setAway(!e.isIntersecting && e.boundingClientRect.top < 0));
    seen.observe(panel);
    return () => seen.disconnect();
  }, [panel]);
  const backToPanel = () => {
    panel?.scrollIntoView({ block: "start" });
    setOpen(true);
  };

  // Jump: the row is drawn once near the screen (Home's LazyRow), so a second scroll once it is lands exactly.
  const jump = (key: string) => {
    const go = () => document.getElementById(rowAnchor(key))?.scrollIntoView({ block: "start" });
    go();
    setTimeout(() => {
      go();
      document.getElementById(rowAnchor(key))?.focus({ preventScroll: true }); // the keyboard goes on from the row
    }, 350);
  };

  const searchAll = () => {
    useStore.getState().setFilters({ ...DEFAULT_FILTERS, q: text });
    scrollTo({ top: 0 });
  };

  const element: ReactNode = (
    <section className="rowf" ref={setPanel} aria-labelledby="rowf-title">
      <div className="rowf-top">
        <div className="rowf-q">
          <h2 id="rowf-title"><span aria-hidden>🎛️</span> {r.title}</h2>
          <p>{r.hint}</p>
        </div>
        <div className="rowf-count" aria-live="polite">
          <b key={shown.length}>{shown.length}</b>
          <span>{filtered ? r.outOf(live.length) : r.onPage}</span>
        </div>
        {filtered && <button className="rowf-clear" onClick={clear}>✕ {r.clear}</button>}
      </div>

      <div className="rowf-search">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" aria-hidden>
          <circle cx="11" cy="11" r="7" /><path d="m20 20-3.5-3.5" />
        </svg>
        <input type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder={r.search} aria-label={r.searchLabel}
          enterKeyHint="search" autoComplete="off" spellCheck={false}
          onKeyDown={(e) => { if (e.key === "Escape" && q) { e.preventDefault(); setQ(""); } }} />
        {q && <button className="rowf-x" onClick={() => setQ("")} aria-label={r.clearSearch}>✕</button>}
      </div>

      <div className="rowf-chips" role="group" aria-label={r.themes}>
        {used.map((t) => {
          const n = count(t.key);
          const on = active.includes(t.key);
          const name = lang === "he" ? t.he : t.en;
          return (
            <button key={t.key} className={"rowf-chip" + (on ? " on" : "")} aria-pressed={on} onClick={() => pick(t.key)}
              aria-label={`${name}, ${r.rows(n)}`}>
              {t.icon && <span className="rowf-icon" aria-hidden>{t.icon}</span>}
              <span>{name}</span>
              <em aria-hidden>{n}</em>
            </button>
          );
        })}
      </div>

      {text && !byName.length && (
        <div className="rowf-empty" role="status">
          <p>{byEvents.length ? r.byEvents(byEvents.length) : r.none}</p>
          {text.length >= 2 && <button className="rowf-all" onClick={searchAll}>{r.searchAll(text)}</button>}
        </div>
      )}

      <div className="rowf-foot">
        <button className={"rowf-index-btn" + (open ? " open" : "")} aria-expanded={open} aria-controls="rowf-index"
          onClick={() => setOpen(!open)} disabled={!shown.length}>
          <span aria-hidden>📑</span> {r.index} <small>{shown.length}</small> <i aria-hidden>▾</i>
        </button>
      </div>
      {open && shown.length > 0 && (
        <nav id="rowf-index" className="rowf-index" aria-label={r.index}>
          <ol>
            {shown.map((x) => (
              <li key={x.key}>
                <button onClick={() => jump(x.key)}>
                  <span dir="auto">{x.title}</span>
                  <small>{x.live}</small>
                </button>
              </li>
            ))}
          </ol>
        </nav>
      )}
    </section>
  );

  const fab: ReactNode = away && (
    <button className={"rowf-fab" + (filtered ? " on" : "")} onClick={backToPanel} aria-label={`${r.fab}: ${r.shown(shown.length, live.length)}`}>
      <span aria-hidden>🎛️</span> {r.fab} <em aria-hidden>{shown.length}</em>
    </button>
  );

  return { shown: new Set(shown.map((x) => x.key)), panel: element, fab };
}
