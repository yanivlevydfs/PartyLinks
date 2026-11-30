import { useEffect, useRef, useState } from "react";
import { DEFAULT_FILTERS, useStore } from "../store";
import { useRowFilterText } from "./i18n";
import { rowAnchor, useRowFilter, useRowFilterStore } from "./rows";
import "./row_filter.css";

/** Jump to a row: it is drawn once near the screen (Home's LazyRow), so a second scroll once it is lands exactly. */
function jumpTo(key: string) {
  const go = () => document.getElementById(rowAnchor(key))?.scrollIntoView({ block: "start" });
  go();
  setTimeout(() => {
    go();
    document.getElementById(rowAnchor(key))?.focus({ preventScroll: true }); // the keyboard goes on from the row
  }, 350);
}

const RowsIcon = () => (
  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" aria-hidden>
    <path d="M4 6h16M4 12h16M4 18h10" />
  </svg>
);

/**
 * The row search, beside the site's search in the hero: finds the home page's rows (~100 of them) by name in
 * Hebrew or English, forgiving of spelling; the rows left counted inside it, and a button opening a list of
 * them to jump to. Works on the rows already loaded: no request per keystroke.
 */
export function RowSearch() {
  const { r } = useRowFilterText();
  const { q, setQ, jump, setJump } = useRowFilterStore();
  const f = useRowFilter();
  const shut = () => setJump(false);
  return (
    <div className="rowsearch" onKeyDown={(e) => e.key === "Escape" && (jump ? shut() : q && setQ(""))}
      onBlur={(e) => !e.currentTarget.contains(e.relatedTarget as Node | null) && shut()}>
      <span className="rowsearch-icon"><RowsIcon /></span>
      <input id="rowsearch" className="search" type="search" value={q} onChange={(e) => setQ(e.target.value)}
        placeholder={r.search} aria-label={r.searchLabel} enterKeyHint="search" autoComplete="off" spellCheck={false} />
      <span className={"rowsearch-n" + (f.filtered ? " on" : "")} aria-live="polite">{f.live.length ? r.rows(f.shown.length) : ""}</span>
      {q && <button className="rowsearch-x" onClick={() => setQ("")} aria-label={r.clearSearch}>✕</button>}
      <button className={"rowsearch-jump" + (jump ? " open" : "")} onClick={() => setJump(!jump)} disabled={!f.shown.length}
        aria-expanded={jump} aria-controls="rowsearch-list" aria-label={r.index} title={r.index}>
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
          <path d="M12 4v13M6 11l6 6 6-6M5 20h14" />
        </svg>
      </button>
      {jump && f.shown.length > 0 && (
        <nav id="rowsearch-list" className="rowsearch-list" aria-label={r.index}>
          <ol>
            {f.shown.map((x) => (
              <li key={x.key}>
                <button onClick={() => { shut(); jumpTo(x.key); }}>
                  <span dir="auto">{x.title}</span><small>{x.live}</small>
                </button>
              </li>
            ))}
          </ol>
        </nav>
      )}
    </div>
  );
}

/** Chips on the line; the other themes open from "more" (the config's order: the most useful first). */
const FIRST_CHIPS = 6;

/** The themes (home_rails.themes): one thin line of small multi-select chips, each with its rows; the first few
 *  and any picked ones on it, the rest in a list under "more". */
export function ThemeChips() {
  const { r, lang } = useRowFilterText();
  const { toggle, clear } = useRowFilterStore();
  const f = useRowFilter();
  const [more, setMore] = useState(false);
  // "More" closes on a tap or focus anywhere else (a blur alone missed a chip that left the line as it was tapped).
  const wrap = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!more) return;
    const away = (e: Event) => !wrap.current?.contains(e.target as Node) && setMore(false);
    document.addEventListener("pointerdown", away);
    document.addEventListener("focusin", away);
    return () => { document.removeEventListener("pointerdown", away); document.removeEventListener("focusin", away); };
  }, [more]);
  const searchAll = () => {
    useStore.getState().setFilters({ ...DEFAULT_FILTERS, q: f.text });
    scrollTo({ top: 0 });
  };
  // No themes (a response from before them): no line at all, rather than an empty one.
  if (!f.used.length && !f.noName) return null;
  const onLine = f.used.filter((t, i) => i < FIRST_CHIPS || f.active.includes(t.key));
  const rest = f.used.filter((t) => !onLine.includes(t));
  const chip = (t: (typeof f.used)[number]) => {
    const on = f.active.includes(t.key);
    const name = lang === "he" ? t.he : t.en;
    return (
      <button key={t.key} className={"rowchip" + (on ? " on" : "")} aria-pressed={on} onClick={() => toggle(t.key)}
        aria-label={`${name}, ${r.rows(t.rows)}`}>
        {t.icon && <span aria-hidden>{t.icon}</span>}{name}<em aria-hidden>{t.rows}</em>
      </button>
    );
  };
  return (
    <>
      {f.used.length > 0 && (
        <div className="rowchips-wrap" ref={wrap} onKeyDown={(e) => e.key === "Escape" && setMore(false)}>
          <div className="rowchips" role="group" aria-label={r.themes}>
            {f.filtered && <button className="rowchip rowchip-clear" onClick={() => { clear(); setMore(false); }} aria-label={r.clearAll}>✕ {r.clear}</button>}
            {onLine.map(chip)}
            {rest.length > 0 && (
              <button className={"rowchip rowchip-more" + (more ? " open" : "")} onClick={() => setMore(!more)}
                aria-expanded={more} aria-controls="rowchips-more">
                {r.more(rest.length)} <i aria-hidden>▾</i>
              </button>
            )}
          </div>
          {more && rest.length > 0 && (
            <div id="rowchips-more" className="rowchips-more" role="group" aria-label={r.themes}>{rest.map(chip)}</div>
          )}
        </div>
      )}
      {f.noName && (
        <p className="rownote" role="status">
          {f.byEvents ? r.byEvents(f.byEvents) : r.none}
          {f.text.length >= 2 && <button onClick={searchAll}>{r.searchAll(f.text)}</button>}
        </p>
      )}
    </>
  );
}

/** Back to the row search once the hero is scrolled away, its jump list open. */
export function RowFab() {
  const { r } = useRowFilterText();
  const f = useRowFilter();
  const setJump = useRowFilterStore((s) => s.setJump);
  const [away, setAway] = useState(false);
  useEffect(() => {
    const box = document.getElementById("rowsearch");
    if (!box || typeof IntersectionObserver === "undefined") return;
    const seen = new IntersectionObserver(([e]) => setAway(!e.isIntersecting && e.boundingClientRect.top < 0));
    seen.observe(box);
    return () => seen.disconnect();
  }, []); // the box is in the hero, drawn before this
  if (!away) return null;
  const back = () => {
    scrollTo({ top: 0 });
    document.getElementById("rowsearch")?.focus({ preventScroll: true });
    setJump(true);
  };
  return (
    <button className={"rowf-fab" + (f.filtered ? " on" : "")} onClick={back} aria-label={`${r.fab}: ${r.rows(f.shown.length)}`}>
      <RowsIcon /> {r.fab} <em aria-hidden>{f.shown.length}</em>
    </button>
  );
}
