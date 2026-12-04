import { useEffect, useRef, useState } from "react";
import { DEFAULT_FILTERS, useStore } from "../store";
import { Loader } from "../ui";
import { useRowFilterText } from "./i18n";
import { rowAnchor, useRowFilter, useRowFilterStore } from "./rows";
import "./row_filter.css";

/** Scroll to a row. A row far down draws only once near the screen (Home's LazyRow, a placeholder's height
 *  until then), so a second scroll once it has drawn lands exactly. Focus stays put: the row gets no tabIndex. */
function jumpTo(key: string) {
  const go = () => document.getElementById(rowAnchor(key))?.scrollIntoView({ block: "start" });
  go();
  setTimeout(go, 350);
}

const RowsIcon = () => (
  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" aria-hidden>
    <path d="M4 6h16M4 12h16M4 18h10" />
  </svg>
);

/** Phone: at the site search's end, the rows left; a tap swaps the box for the row search (Home). */
export function RowsToggle({ onClick }: { onClick: () => void }) {
  const { r } = useRowFilterText();
  const f = useRowFilter();
  return (
    <button type="button" className={"rows-toggle" + (f.filtered ? " on" : "")} onClick={onClick}
      aria-label={`${r.search}: ${r.rows(f.shown.length)}`} title={r.search}>
      <RowsIcon />
      {/* The rows' count: the loader in the badge until the rows are here, not a badge that appears later. */}
      {!f.ready ? <em aria-hidden className="rows-wait"><Loader small /></em> : f.live.length > 0 && <em aria-hidden>{f.shown.length}</em>}
    </button>
  );
}

/**
 * The row search, beside the site's search in the hero: finds the home page's rows (~100) by name in Hebrew or
 * English, forgiving of spelling, the rows left counted inside it. Works on the rows already loaded: no request
 * per keystroke. `onBack` (phone, where it takes the site search's place): a back button at its start, and the
 * box takes focus as it opens.
 */
export function RowSearch({ onBack }: { onBack?: () => void } = {}) {
  const { r } = useRowFilterText();
  const { q, setQ } = useRowFilterStore();
  const f = useRowFilter();
  const [jump, setJump] = useState(false);
  // The jump list closes on a tap or focus anywhere else.
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!jump) return;
    const away = (e: Event) => !box.current?.contains(e.target as Node) && setJump(false);
    document.addEventListener("pointerdown", away);
    document.addEventListener("focusin", away);
    return () => { document.removeEventListener("pointerdown", away); document.removeEventListener("focusin", away); };
  }, [jump]);
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => { if (onBack) input.current?.focus(); }, [onBack]);
  return (
    <div className="rowsearch" ref={box} onKeyDown={(e) => e.key === "Escape" && (jump ? setJump(false) : q && setQ(""))}>
      <span className="rowsearch-icon"><RowsIcon /></span>
      <input id="rowsearch" ref={input} className="search" type="search" value={q} onChange={(e) => setQ(e.target.value)}
        placeholder={r.search} aria-label={r.searchLabel} enterKeyHint="search" autoComplete="off" spellCheck={false} />
      {!f.ready ? <span className="rowsearch-n"><Loader small /></span> : f.live.length > 0 && (
        <span className={"rowsearch-n" + (f.filtered ? " on" : "")} aria-live="polite">{r.rows(f.shown.length)}</span>
      )}
      {onBack ? <button type="button" className="rowsearch-x rowsearch-back" onClick={onBack} aria-label={r.back}>✕</button>
        : q && <button type="button" className="rowsearch-x" onClick={() => setQ("")} aria-label={r.clearSearch}>✕</button>}
      <button type="button" className={"rowsearch-jump" + (jump ? " open" : "")} onClick={() => setJump(!jump)} disabled={!f.shown.length}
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
                <button type="button" onClick={() => { setJump(false); jumpTo(x.key); }}>
                  <RowTitle title={x.title} />
                </button>
              </li>
            ))}
          </ol>
        </nav>
      )}
    </div>
  );
}

/** A row's leading emoji (a title's own icon, "⏰ מתחיל בעוד רגע"), split off into its own column. */
const LEAD_ICON = /^(\p{Extended_Pictographic}[\u{FE0F}\u{200D}\p{Extended_Pictographic}]*)\s+/u;

/** The jump list's line: the icon in a fixed column (empty for a row without one), so every title starts in line. */
function RowTitle({ title }: { title: string }) {
  const lead = LEAD_ICON.exec(title);
  return (
    <>
      <i className="rowsearch-ico" aria-hidden>{lead?.[1]}</i>
      <span dir="auto">{lead ? title.slice(lead[0].length) : title}</span>
    </>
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
  // Until the rows are here (a first visit: no copy kept in this browser), the loader holds the chips' line: the
  // quiz and the rows under it do not move down when the chips arrive.
  if (!f.ready) return <div className="rowchips-wrap"><div className="rowchips rowchips-wait"><Loader small /></div></div>;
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
