// The home page's full list ("show all", a search, a landing page): every matching event, quick to scan.
// A bar that stays under the header (count, sort, list / grid, filters), the events under a header per day when
// sorted by date, a dense list view (a line per event) beside the cards, and the next page loading by itself
// as the end comes near (the "load more" button stays for keyboards and when the observer cannot run).
import { Fragment, useEffect, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { useEvents, useLoadShare, type Params } from "../api";
import { MOBILE, useMedia } from "../Filters";
import { genreLabel } from "../i18n";
import { SaveButton } from "../saved/SaveButton";
import type { EventPage, EventSummary } from "../types";
import { Card, eventPath, Img, label, Loader, priceLabel, Select, sized, today, tomorrow, useT, when } from "../ui";
import { useListText } from "./i18n";
import "./event_list.css";

type View = "list" | "grid";
const VIEW_KEY = "eventView";
function savedView(): View {
  try {
    const v = localStorage.getItem(VIEW_KEY);
    if (v === "list" || v === "grid") return v;
  } catch { /* private mode */ }
  return "grid";
}

/** The sort orders the API takes (api.py EventSort). */
export const SORTS = ["start_at", "-group_size", "min_price", "-min_price", "-last_seen_at"] as const;

/** ``filtersOn``: how many filters are set (the bar's filter button shows it). */
export function EventList({ params, sort, onSort, filtersOn = 0, empty }: {
  params: Params; sort: string; onSort: (sort: string) => void; filtersOn?: number; empty?: (page?: EventPage) => ReactNode;
}) {
  const { t } = useT();
  const l = useListText();
  const mobile = useMedia(MOBILE);
  const [view, setViewState] = useState<View>(savedView);
  const setView = (v: View) => {
    setViewState(v);
    try { localStorage.setItem(VIEW_KEY, v); } catch { /* private mode */ }
  };
  const [loaded, onProgress] = useLoadShare();
  const q = useEvents({ ...params, sponsored: "true" }, onProgress);
  const items = q.data?.pages.flatMap((p) => p.items) ?? [];
  const first = q.data?.pages[0];
  const total = first?.total ?? 0;

  // The next page as the list's end comes within a screen or so.
  const end = useRef<HTMLDivElement>(null);
  const { hasNextPage, isFetchingNextPage, fetchNextPage } = q;
  useEffect(() => {
    const el = end.current;
    if (!el || !hasNextPage || typeof IntersectionObserver === "undefined") return;
    const io = new IntersectionObserver((seen) => {
      if (seen.some((s) => s.isIntersecting) && !isFetchingNextPage) fetchNextPage();
    }, { rootMargin: "900px 0px" });
    io.observe(el);
    return () => io.disconnect();
  }, [hasNextPage, isFetchingNextPage, fetchNextPage, items.length]);

  // The bar's filter button only once the filter panel above has scrolled away: never two of them on screen.
  const [panelSeen, setPanelSeen] = useState(true);
  useEffect(() => {
    const panel = document.querySelector(".filters");
    if (!panel || typeof IntersectionObserver === "undefined") return;
    const io = new IntersectionObserver(([s]) => setPanelSeen(s.isIntersecting));
    io.observe(panel);
    return () => io.disconnect();
  }, []);

  const openFilters = () => {
    // The filter panel sits above the list: the phone opens its sheet, a desktop scrolls back up to it.
    if (mobile) document.querySelector<HTMLButtonElement>(".filters .f-open")?.click();
    else document.querySelector(".filters")?.scrollIntoView({ behavior: "smooth", block: "start" });
  };

  const sortName: Record<string, string> = {
    start_at: l.sortDate, "-group_size": l.sortTrending, min_price: l.sortPriceUp, "-min_price": l.sortPriceDown, "-last_seen_at": l.sortNew,
  };
  const bar = (
    <div className="el-bar">
      <span className="el-count" aria-live="polite">{q.isPending ? <Loader small /> : t.results(total)}</span>
      <button className={"el-filters" + (panelSeen ? " away" : "")} onClick={openFilters} tabIndex={panelSeen ? -1 : undefined} aria-hidden={panelSeen || undefined}>
        <svg viewBox="0 0 24 24" aria-hidden><path d="M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12M20 18h0" /><circle cx="16" cy="6" r="2" /><circle cx="10" cy="12" r="2" /><circle cx="18" cy="18" r="2" /></svg>
        {l.filters}{filtersOn > 0 && <b>{filtersOn}</b>}
      </button>
      <div className="el-sort">
        <Select value={sort} onChange={onSort} label={t.sort} options={SORTS.map((s) => [s, sortName[s]])} />
      </div>
      <div className="view-toggle" role="group">
        <button type="button" aria-pressed={view === "list"} aria-label={t.viewList} title={t.viewList} onClick={() => setView("list")}>
          <svg viewBox="0 0 24 24" aria-hidden><path d="M4 6h16M4 12h16M4 18h16" /></svg>
        </button>
        <button type="button" aria-pressed={view === "grid"} aria-label={t.viewGrid} title={t.viewGrid} onClick={() => setView("grid")}>
          <svg viewBox="0 0 24 24" aria-hidden><rect x="4" y="4" width="6.5" height="6.5" rx="1.5" /><rect x="13.5" y="4" width="6.5" height="6.5" rx="1.5" /><rect x="4" y="13.5" width="6.5" height="6.5" rx="1.5" /><rect x="13.5" y="13.5" width="6.5" height="6.5" rx="1.5" /></svg>
        </button>
      </div>
    </div>
  );

  if (q.isError) return <>{bar}<p className="msg">{t.error}</p></>;
  if (q.isPending) return <>{bar}<Loader progress={loaded || undefined} /></>;

  // Paid placements come first on page one, marked: always as cards, above the days.
  const paid = items.filter((e) => e.sponsored);
  const rest = items.filter((e) => !e.sponsored);
  // By date: a header per day, in the list's order. Other sorts: one run, no headers.
  const days: [string | null, EventSummary[]][] = [];
  for (const e of rest) {
    const key = sort === "start_at" ? e.local_date ?? "" : null;
    const last = days.at(-1);
    if (last && last[0] === key) last[1].push(e); else days.push([key, [e]]);
  }
  const capped = !q.hasNextPage && items.length < total;

  return (
    <>
      {bar}
      {first?.widened && first.widened_q && <p className="msg widened">{t.widened(String(params.q ?? ""), first.widened, first.widened_q)}</p>}
      {items.length === 0 && (empty?.(first) ?? <p className="msg">{t.empty}</p>)}
      {paid.length > 0 && <div className="grid el-paid">{paid.map((e) => <Card key={e.id} e={e} />)}</div>}
      <div className={(view === "list" ? "el-list" : "grid") + (q.isPlaceholderData ? " stale" : "")} aria-busy={q.isPlaceholderData}>
        {days.map(([day, evs], i) => (
          <Fragment key={(day ?? "all") + i}>
            {day !== null && <DayHead day={day} />}
            {evs.map((e) => (view === "list" ? <Row key={e.id} e={e} dated={day === null} /> : <Card key={e.id} e={e} />))}
          </Fragment>
        ))}
      </div>
      <div ref={end} className="more">
        {q.hasNextPage && (
          <button onClick={() => q.fetchNextPage()} disabled={q.isFetchingNextPage}>
            {q.isFetchingNextPage ? <Loader small /> : t.loadMore}
          </button>
        )}
        {items.length > 0 && <span className="el-shown">{l.shown(items.length, total)}</span>}
        {capped && <p className="msg">{l.capped}</p>}
      </div>
    </>
  );
}

/** A day's header: "היום · יום חמישי, 10.12". No count: a day may go on in the next page, not loaded yet. */
function DayHead({ day }: { day: string }) {
  const { t } = useT();
  const l = useListText();
  const name = !day ? l.noDate
    : new Date(day + "T12:00:00Z").toLocaleDateString(t.locale, { timeZone: "UTC", weekday: "long", day: "numeric", month: "numeric" });
  const near = day === today() ? l.today : day === tomorrow() ? l.tomorrow : null;
  return (
    <h3 className="el-day">
      {near && <b>{near}</b>}<span>{name}</span>
    </h3>
  );
}

/** One event in the dense list: hour, picture, title, place and genre, price; the heart beside it.
 *  ``dated``: no day headers above it (another sort), so its day shows over the hour. */
function Row({ e, dated }: { e: EventSummary; dated: boolean }) {
  const { t, lang } = useT();
  const l = useListText();
  const price = priceLabel({
    ...e, min_price: e.group_min_price ?? e.min_price, has_free_entry: e.group_has_free_entry ?? e.has_free_entry,
    entry_type: e.group_entry_type ?? e.entry_type,
  }, t);
  const hour = when(e, t, { hour: "2-digit", minute: "2-digit" });
  const place = [e.venue_name, e.city ?? (e.area && label(t.areas, e.area))].filter(Boolean).join(" · ");
  return (
    <div className="el-row-wrap">
      <Link className="el-row" to={eventPath(e)}>
        <span className="el-hour">
          {dated && <small>{when(e, t, { day: "numeric", month: "numeric" })}</small>}{hour || (dated ? "" : "—")}
        </span>
        <Img src={sized(e.cover_url ?? e.image_url, 640)} alt="" className="el-pic" text={e.title} />
        <span className="el-main">
          <b dir="auto">{e.title}</b>
          <small dir="auto">{[place, e.genres[0] && genreLabel(lang, e.genres[0])].filter(Boolean).join(" · ")}</small>
          {e.is_sold_out ? <span className="el-price sold">{l.soldOut}</span>
            : price && <span className={"el-price" + (price === t.free ? " free" : "")}>{price}</span>}
        </span>
      </Link>
      <SaveButton eventId={e.id} />
    </div>
  );
}
