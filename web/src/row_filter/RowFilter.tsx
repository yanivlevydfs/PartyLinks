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
