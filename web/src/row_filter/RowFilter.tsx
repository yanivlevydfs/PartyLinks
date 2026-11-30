import { useEffect, useRef, useState } from "react";
import { DEFAULT_FILTERS, useStore } from "../store";
import { useRowFilterText } from "./i18n";
import { useRowFilter, useRowFilterStore } from "./rows";
import "./row_filter.css";

const RowsIcon = () => (
  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" aria-hidden>
    <path d="M4 6h16M4 12h16M4 18h10" />
  </svg>
);

/**
 * The row search, beside the site's search in the hero: finds the home page's rows (~100) by name in Hebrew or
 * English, forgiving of spelling, the rows left counted inside it. Works on the rows already loaded: no request
 * per keystroke.
 */
export function RowSearch() {
  const { r } = useRowFilterText();
  const { q, setQ } = useRowFilterStore();
  const f = useRowFilter();
  return (
    <div className="rowsearch" onKeyDown={(e) => e.key === "Escape" && q && setQ("")}>
      <span className="rowsearch-icon"><RowsIcon /></span>
      <input id="rowsearch" className="search" type="search" value={q} onChange={(e) => setQ(e.target.value)}
        placeholder={r.search} aria-label={r.searchLabel} enterKeyHint="search" autoComplete="off" spellCheck={false} />
      {f.live.length > 0 && (
        <span className={"rowsearch-n" + (f.filtered ? " on" : "")} aria-live="polite">{r.rows(f.shown.length)}</span>
      )}
      {q && <button type="button" className="rowsearch-x" onClick={() => setQ("")} aria-label={r.clearSearch}>✕</button>}
    </div>
  );
}

/** Under the searches: a search no row is named by, what was found instead and a search of the whole site. */
export function RowNote() {
  const { r } = useRowFilterText();
  const f = useRowFilter();
  if (!f.noName) return null;
  const searchAll = () => {
    useStore.getState().setFilters({ ...DEFAULT_FILTERS, q: f.text });
    scrollTo({ top: 0 });
  };
  return (
    <p className="rownote" role="status">
      {f.byEvents ? r.byEvents(f.byEvents) : r.none}
      {f.text.length >= 2 && <button type="button" onClick={searchAll}>{r.searchAll(f.text)}</button>}
    </p>
  );
}

/** Chips on the line; the other themes open from "more" (the config's order: the most useful first). */
const FIRST_CHIPS = 6;

/** The themes (home_rails.themes): one thin line of small multi-select chips under the searches, scrolling sideways;
 *  the first few and any picked ones on it, the rest in a small panel under "more". */
export function ThemeChips() {
  const { r, lang } = useRowFilterText();
  const { toggle, clear } = useRowFilterStore();
  const f = useRowFilter();
  const [more, setMore] = useState(false);
  // "More" closes on a tap or focus anywhere else.
  const wrap = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!more) return;
    const away = (e: Event) => !wrap.current?.contains(e.target as Node) && setMore(false);
    document.addEventListener("pointerdown", away);
    document.addEventListener("focusin", away);
    return () => { document.removeEventListener("pointerdown", away); document.removeEventListener("focusin", away); };
  }, [more]);
  // No themes (a response from before them): no line at all, rather than an empty one.
  if (!f.used.length) return null;
  const onLine = f.used.filter((t, i) => i < FIRST_CHIPS || f.active.includes(t.key));
  const rest = f.used.filter((t) => !onLine.includes(t));
  const chip = (t: (typeof f.used)[number]) => {
    const on = f.active.includes(t.key);
    const name = lang === "he" ? t.he : t.en;
    return (
      <button type="button" key={t.key} className={"rowchip" + (on ? " on" : "")} aria-pressed={on} onClick={() => toggle(t.key)}
        aria-label={`${name}, ${r.rows(t.rows)}`}>
        {t.icon && <span aria-hidden>{t.icon}</span>}{name}<em aria-hidden>{t.rows}</em>
      </button>
    );
  };
  return (
    <div className="rowchips-wrap" ref={wrap} onKeyDown={(e) => e.key === "Escape" && setMore(false)}>
      <div className="rowchips" role="group" aria-label={r.themes}>
        {f.filtered && (
          <button type="button" className="rowchip rowchip-clear" onClick={() => { clear(); setMore(false); }} aria-label={r.clearAll}>✕ {r.clear}</button>
        )}
        {onLine.map(chip)}
        {rest.length > 0 && (
          <button type="button" className={"rowchip rowchip-more" + (more ? " open" : "")} onClick={() => setMore(!more)}
            aria-expanded={more} aria-controls="rowchips-more">
            {r.more(rest.length)} <i aria-hidden>▾</i>
          </button>
        )}
      </div>
      {more && rest.length > 0 && (
        <div id="rowchips-more" className="rowchips-more" role="group" aria-label={r.themes}>{rest.map(chip)}</div>
      )}
    </div>
  );
}
