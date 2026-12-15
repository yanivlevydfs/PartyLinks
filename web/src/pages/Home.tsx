import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { CityBar } from "../city/CityBar";
import { useQuery } from "@tanstack/react-query";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import { ForYouRow } from "../alerts/ForYouRow";
import { holidayWhen, useCategories, useCitiesIndex, useEvents, useHolidays, useLandingInfo, useRails, useSuggest, type Holiday } from "../api";
import { Filters, filterParams, filtersOn, MOBILE, Relax, useMedia } from "../Filters";
import { EventList } from "../event_list/EventList";
import { CITIES, genreLabel } from "../i18n";
import { DEFAULT_FILTERS, useStore, type Filters as FilterState } from "../store";
import { artistPath, CardSkeletons, GridLoading, Hero, Loader, Related, TZ, useT, useTitle, venuePath } from "../ui";
import type { EventSummary } from "../types";
import { Quiz } from "./Quiz";
import { RailPinButton } from "../home_pins/PinButtons";
import { RailCard } from "../home_pins/RailCard";
import { useWeb } from "../site_params/useWeb";
import { bestMatches } from "../suggest_match";
import { RowNote, RowSearch, RowsToggle, ThemeChips } from "../row_filter/RowFilter";
import { useRowFilterText } from "../row_filter/i18n";
import { rowPath } from "../row_page/path";
import { rowAnchor, useRowFilter } from "../row_filter/rows";

export type HeroTitle = { days: string[]; start: number; end: number; he: string; en: string };
const DAYS = ["sun", "mon", "tue", "wed", "thu", "fri", "sat"];

/** The home hero's headline at this Israel time from site.hero_titles (settings.yaml, the first match), else null. */
export function heroTitle(rules: HeroTitle[] | undefined, now = new Date()): HeroTitle | null {
  const parts = new Intl.DateTimeFormat("en-US", { timeZone: TZ, weekday: "short", hour: "numeric", hourCycle: "h23" }).formatToParts(now);
  const day = DAYS.indexOf((parts.find((p) => p.type === "weekday")?.value ?? "").toLowerCase());
  const hour = Number(parts.find((p) => p.type === "hour")?.value) % 24;
  for (const r of rules ?? []) {
    const wraps = r.end <= r.start; // 22 → 5 past midnight; start == end the whole day
    const inside = wraps ? hour >= r.start || hour < r.end : hour >= r.start && hour < r.end;
    // After midnight a wrapped span is still the day it began on.
    const begun = wraps && hour < r.end ? (day + 6) % 7 : day;
    if (inside && (!r.days?.length || r.days.includes(DAYS[begun]))) return r;
  }
  return null;
}

// Regions with a /region/<key> page (seo.py REGION_NAMES); Tel Aviv and Eilat are city pages.
const REGION_PAGES = ["gush_dan", "sharon", "jerusalem", "haifa", "galilee", "negev"];
// /price/<slug> pages of the price bands (seo.py PRICE_PAGES).
const PRICE_PAGES: Record<string, string> = { "under-50": "u50", "50-150": "50_150", "150-300": "150_300", "300-plus": "300p" };

/** The landing URL that shows exactly these filters (/genre/techno, /city/tel-aviv/tonight, /region/sharon...), else "/".
 *  ``town``: the open /city/<slug> page of a town not in CITIES (its name came from the server), so its filter maps back
 *  to its own page instead of "/". */
export function landingPath(f: FilterState, holidays: Holiday[] = [], town?: { slug: string; he: string }): string {
  const rest = { ...f, q: "", sort: DEFAULT_FILTERS.sort, when: "all", genres: [], regions: [], areas: [], city: null, price: "" };
  if (JSON.stringify(rest) !== JSON.stringify(DEFAULT_FILTERS)) return "/";
  // A holiday's dates alone (a season holiday's: with its genre): its page (/holiday/hanukkah, /holiday/christmas).
  const own = (h: Holiday) => (h.genre ? f.genres.length === 1 && f.genres[0] === h.genre : !f.genres.length);
  const holiday = holidays.find((h) => h.page && holidayWhen(h) === f.when && (!h.genre || own(h)));
  if (holiday) return own(holiday) && !f.regions.length && !f.areas.length && !f.city && !f.price ? `/holiday/${holiday.key}` : "/";
  if (f.price) {
    const slug = Object.keys(PRICE_PAGES).find((k) => PRICE_PAGES[k] === f.price);
    const alone = f.when === "all" && !f.genres.length && !f.regions.length && !f.areas.length && !f.city;
    return slug && alone ? `/price/${slug}` : "/";
  }
  // "Open now" has one page of its own (/now), not one per genre or city.
  if (f.when === "now") return !f.genres.length && !f.regions.length && !f.areas.length && !f.city ? "/now" : "/";
  if (f.regions.length === 1 && REGION_PAGES.includes(f.regions[0]) && !f.city && !f.areas.length && !f.genres.length && f.when === "all")
    return `/region/${f.regions[0].replace("_", "-")}`;
  const where = f.regions.length > 1 || f.areas.length ? undefined
    : f.regions[0] === "tel_aviv" ? "tel-aviv"
    : f.city ? Object.keys(CITIES).find((k) => CITIES[k].he === f.city) ?? (town?.he === f.city ? town.slug : undefined)
    : !f.regions.length ? "" : undefined;
  const when = f.when === "all" ? "" : f.when === "tonight" || f.when === "weekend" ? f.when : undefined;
  if (where === undefined || when === undefined || f.genres.length > 1) return "/";
  if (where) return `/city/${where}` + (f.genres.length ? `/${f.genres[0]}` : "") + (when ? `/${when}` : "");
  if (f.genres.length) return `/genre/${f.genres[0]}` + (when ? `/${when}` : "");
  return when ? `/${when}` : "/";
}

// Landing routes (/tonight, /weekend, /genre/:genre[/tonight|weekend], /city/:city[/:genre][/tonight|weekend]) are the home page with its filters preset;
// the server renders the same URLs with their own title, description and FAQ for crawlers.
export default function Home({ landing }: { landing?: "now" | "tonight" | "weekend" | "genre" | "city" | "region" | "price" | "holiday" }) {
  const { t, lang } = useT();
  const set = useStore((s) => s.setFilters);
  const f = useStore((s) => s.filters);
  const cats = useCategories().data;
  const { genre, when, city, sub, region, band, holiday: holidayKey } = useParams();
  const holidays = useHolidays().data?.holidays;
  const holiday = landing === "holiday" ? holidays?.find((h) => h.key === holidayKey) : undefined;
  const subWhen = sub === "tonight" || sub === "weekend" ? sub : undefined;
  const cityWhen = subWhen ?? (landing === "city" && (when === "tonight" || when === "weekend") ? when : undefined); // /city/x/techno/weekend
  // Info from the server: title, intro, related links, and the names of a town that is not in CITIES.
  const infoQuery = useLandingInfo(useLocation().pathname, lang);
  const info = infoQuery.data;
  const cityName = landing === "city" && city ? CITIES[city] ?? info?.city ?? undefined : undefined;

  // A landing page starts from a clean filter (keeping the search text) with its own preset;
  // the plain home page drops that preset again (but keeps filters the visitor chose there).
  useEffect(() => {
    const { preset, setPreset, filters } = useStore.getState();
    setPreset(!!landing);
    if (!landing) {
      if (preset) {
        set({ ...DEFAULT_FILTERS, q: filters.q });
        useStore.getState().setQuizDone(false); // back from a landing page: ask again
      }
      return;
    }
    set({
      ...DEFAULT_FILTERS,
      q: filters.q,
      sort: filters.sort,
      when: landing === "now" || landing === "tonight" || landing === "weekend" ? landing : landing === "genre" && (when === "tonight" || when === "weekend") ? when : cityWhen ?? "all",
      genres: landing === "genre" && genre ? [genre] : sub && !subWhen ? [sub] : [],
      regions: landing === "region" && region ? [region.replace("-", "_")] : [],
      price: landing === "price" && band ? PRICE_PAGES[band] ?? "" : "",
    });
  }, [landing, genre, when, city, sub, region, band, set, cityWhen, subWhen]); // the last two: plain strings from the address
  // /city/:city: the city's region comes with the categories (Tel Aviv's is known: the target city, as landingPath).
  const cityRegion = cityName && (city === "tel-aviv" ? "tel_aviv" : cats?.cities.find((c) => c.value === cityName.he)?.area);
  // The list waits for the city's whole filter (its name, its region): a list fetched for half of it would be
  // replaced under the reader a moment later (a big layout shift).
  const cityPending = (landing === "city" && (!cityName || (!cityRegion && !cats)))
    || (landing === "holiday" && !holiday && !holidays); // a holiday's list waits for its dates too
  useEffect(() => {
    if (cityName) set({ regions: cityRegion ? [cityRegion] : [], areas: [], city: cityRegion === "tel_aviv" ? null : cityName.he });
  }, [cityName, cityRegion, set, sub, when]); // sub, when: the preset above starts clean at each of the city's pages, so the city goes back in
  // /holiday/:key: its dates come with the holiday list.
  useEffect(() => {
    if (holiday) set({ when: holidayWhen(holiday), ...(holiday.genre ? { genres: [holiday.genre] } : {}) });
  }, [holiday, set]);
  // A season holiday's genre came with its page: other dates picked there are not that page, so it goes with them.
  const seasonGenre = landing === "holiday" ? holiday?.genre : undefined;
  useEffect(() => {
    if (holiday && seasonGenre && f.when !== holidayWhen(holiday) && f.genres.length === 1 && f.genres[0] === seasonGenre)
      set({ genres: [] });
  }, [f.when, f.genres, holiday, seasonGenre, set]);
  // Filters picked here move the address to their landing URL (techno: /genre/techno), so it can be shared.
  // Not on mount: a remount (back from an event) keeps the route it came with.
  const navigate = useNavigate();
  const { pathname, search } = useLocation();
  const mounted = useRef(f);
  useEffect(() => {
    if (f === mounted.current) return;
    if (landing === "holiday" && !holiday) return; // its dates are still on their way: not a filter change
    // A town's name and region are still on their way: its half-made filter is no filter change either (a town not
    // in CITIES was sent to "/" before its name came, 1.12.2026).
    if (cityPending) return;
    const town = landing === "city" && city && cityName ? { slug: city, he: cityName.he } : undefined;
    const path = landingPath(f, holidays, town);
    if (path === pathname) return;
    useStore.getState().setPreset(false); // the target page keeps these filters instead of resetting them
    // Filters with no page of their own ("tomorrow" in Tel Aviv) go to "/": their list there, not the "where to?" quiz.
    if (path === "/" && filtersOn(f)) useStore.getState().setQuizDone(true);
    navigate(path + search, { replace: true });
  }, [f]); // eslint-disable-line react-hooks/exhaustive-deps

  const g = genreLabel(lang, genre ?? "");
  const title =
    landing === "genre" ? (when === "tonight" ? t.landing.genreTonight(g) : when === "weekend" ? t.landing.genreWeekend(g) : t.landing.genre(g))
    : landing === "city" ? t.landing.city(cityName?.[lang] ?? city ?? "")
    : landing === "region" ? t.landing.city(t.areas[region?.replace("-", "_") ?? ""] ?? "")
    : landing === "price" ? t.prices[PRICE_PAGES[band ?? ""] as keyof typeof t.prices] ?? ""
    : landing === "holiday" ? t.landing.holiday(holiday?.[lang] ?? "")
    : landing ? t.landing[landing] : t.tagline;
  const heading = (landing && info?.title) || title;
  // One heading from the start (the owner, 4.12.2026): until the server's title comes, the line waits empty instead of
  // showing the app's own wording first ("מה עושים ב?" with no holiday, a town's Latin slug) and then changing.
  const headingPending = (!!landing && infoQuery.isPending)
    || (landing === "holiday" && !holiday && !info?.title) || (landing === "city" && !cityName && !info?.title);
  useTitle(landing ? heading : undefined);
  // Back on "/" from a landing address (a filter dropped): the site's own title again, as the server sends it.
  useEffect(() => {
    if (!landing) document.title = lang === "he" ? "אירועים ומסיבות בישראל: לאן יוצאים הערב? · SPOTX" : "Events and parties in Israel: what's on tonight? · SPOTX";
  }, [landing, lang]);

  // Debounce the search box; the store keeps what was typed. A new search starts from a clean
  // filter, so leftover filters (date, area, genre...) never hide what was searched for.
  const debounce = useWeb().home_search_debounce_ms;
  const [q, setQ] = useState(f.q);
  const [suggest, setSuggest] = useState(false);
  const sent = useRef(f.q); // the last search this box sent: any other change (a "did you mean") is shown in it
  useEffect(() => {
    const id = setTimeout(() => {
      const text = q.trim();
      // One letter matches nearly everything (and the API wants 2+): the list waits for the second.
      if (text.length === 1 || text === useStore.getState().filters.q) return;
      sent.current = text;
      set(text ? { ...DEFAULT_FILTERS, q: text } : { q: text });
    }, debounce);
    return () => clearTimeout(id);
  }, [q, set, debounce]);
  useEffect(() => {
    if (f.q !== sent.current) {
      sent.current = f.q;
      setQ(f.q);
    }
  }, [f.q]);

  // The plain home page asks "where to?" first; a search, a landing page or an answered quiz shows the list.
  const quizDone = useStore((s) => s.quizDone);
  const quiz = !landing && !f.q && !quizDone;
  // The headline by the hour (site.hero_titles), from the ["site"] query other parts share; checked every 5 minutes.
  // The rendered page brings /site's answer (main.tsx seeds the query); only the bare app shell waits for it, with the
  // loader in the headline's line, never "לאן יוצאים?" that then changes (the owner, 4.12.2026).
  const siteRules = useQuery({ queryKey: ["site"], queryFn: () => fetch("/site").then((r) => r.json() as Promise<{ hero_titles?: HeroTitle[] }>) });
  const heroRules = siteRules.data?.hero_titles;
  const heroPending = siteRules.isPending;
  const [clock, setClock] = useState(() => new Date());
  useEffect(() => {
    const id = setInterval(() => setClock(new Date()), 5 * 60e3);
    return () => clearInterval(id);
  }, []);
  const hero = heroTitle(heroRules, clock);
  // Everything on the site: the quiz's own unfiltered query, so the cache answers it, no extra request.
  const all = useEvents(filterParams({ ...DEFAULT_FILTERS, sort: f.sort })).data?.pages[0]?.total;
  const rowText = useRowFilterText().r;
  // Phone: one box at a time, the site search with a rows button at its end, or the row search in its place.
  const mobile = useMedia(MOBILE);
  const [rowBox, setRowBox] = useState(false);
  const rowsHere = quiz && mobile && rowBox;
  const closeRows = useCallback(() => setRowBox(false), []);
  const again = () => {
    set({ ...DEFAULT_FILTERS, sort: f.sort });
    useStore.getState().setQuizDone(false);
  };

  return (
    <>
      <Hero title={quiz ? (hero?.[lang] ?? t.quiz.title) : heading} className={quiz ? "hero-quiz" : undefined} pending={quiz ? heroPending : headingPending}>
        {/* Its line is there from the start, the small loader where the count goes: the search under it never moves down. */}
        {quiz && <p className="hero-pitch"><b>{all ? all.toLocaleString(t.locale) : <Loader small />}</b> {t.quiz.pitch}</p>}
        {/* Suggestions stay open while focus is anywhere in the box (Tab into them), close on leaving or Escape. */}
        {/* With the quiz, the home rows under it (~100) get a search of their own beside the site's (row_filter). */}
        <div className={quiz ? "search-pair" : undefined}>
          {!rowsHere && (
            <div className="search-box" onFocus={() => setSuggest(true)} onKeyDown={(e) => e.key === "Escape" && setSuggest(false)}
              onBlur={(e) => !e.currentTarget.contains(e.relatedTarget as Node | null) && setSuggest(false)}>
              <input className="search" type="search" value={q} onChange={(e) => setQ(e.target.value)}
                placeholder={quiz ? rowText.site : t.search} aria-label={quiz ? rowText.site : t.search} />
              {suggest && <Suggestions q={q} />}
              {quiz && mobile && <RowsToggle onClick={() => setRowBox(true)} />}
            </div>
          )}
          {quiz && (!mobile || rowBox) && <RowSearch onBack={mobile ? closeRows : undefined} />}
        </div>
        {quiz && <ThemeChips />}
        {quiz && <RowNote />}
      </Hero>
      <main className="wrap">
        {/* "For you" always sits under the quiz or the filters, never above them. */}
        {quiz ? (
          <>
            <Quiz />
            <ForYouRow />
            <Trending filter />
          </>
        ) : (
          <>
            {!landing && !f.q && <button className="quiz-again" onClick={again}>✨ {t.quiz.again}</button>}
            {/* The intro's place is kept, with the loader, until /landing-info answers: filters and list never jump down. */}
            {landing && infoQuery.isPending ? <p className="landing-intro"><Loader small /></p>
              : landing && info?.intro && <p className="landing-intro">{info.intro}</p>}
            {landing === "city" && <CityBar />}
            <Filters noSort />
            {/* The full list ("show all") is the list alone: no "for you" row between the filters and the events. */}
            {/* Nothing found: a close name to try, and what is hot meanwhile instead of an empty page. */}
            {cityPending ? <GridLoading />
              : <EventList params={filterParams(f)} sort={f.sort} onSort={(sort) => set({ sort })} filtersOn={filtersOn(f)}
                  empty={(page) => <><Relax didYouMean={page?.did_you_mean} />{f.q && <Trending />}</>} />}
            {landing && <Related path={pathname} />}
          </>
        )}
      </main>
    </>
  );
}

/** "Trending" (sold on the most ticket sites in two weeks), then a row per audience for the month ahead:
 *  all from one cached request (/events/rails), drawn from the visitor's last copy until it arrives. */
export function Trending({ rows, filter }: { rows?: number; filter?: boolean } = {}) {
  const { t, lang } = useT();
  const q = useRails();
  // `filter`: only the rows the row search in the hero leaves (row_filter); each row draws and scrolls as ever.
  const keys = useRowFilter().keys;
  const rails = Object.entries(q.data?.rails ?? {}).slice(0, rows).filter(([key]) => !filter || !keys || keys.has(key));
  if (q.isPending) return <Rail title={t.trending} sub={t.trendingSub} pool={undefined} />;
  const holiday = q.data?.holiday;
  const art = q.data?.art ?? {}; // a row's banner, from the server (home_rails.rows[].art, holiday_pages.art)
  // The first rows draw at once; each later one only as the visitor scrolls near it (~100 rows of 12 cards
  // drawn together made the home page slow, 28.11.2026).
  return <>{rails.map(([key, pool], i) => {
    const row = key === "trending"
      ? <Rail rail={key} title={t.trending} sub={t.trendingSub} pool={pool} to={rowPath(key)} />
      : key === "holiday" ? holiday && <Rail rail={key} title={t.holidayRail(holiday[lang])} sub={t.holidayRailSub} pool={pool} art={art[key]} to={`/holiday/${holiday.key}`} />
      : t.rails[key] && <Rail rail={key} title={t.rails[key][0]} sub={t.rails[key][1]} pool={pool} art={art[key]} to={rowPath(key)} />;
    // The id: the row search's jump list (row_filter) scrolls to it.
    return row ? (i < EAGER_ROWS ? <div key={key} id={rowAnchor(key)}>{row}</div> : <LazyRow key={key} id={rowAnchor(key)}>{row}</LazyRow>) : null;
  })}</>;
}

const EAGER_ROWS = 6;

/** Its row only once it is near the screen (a row's height of room until then, so the page doesn't jump). */
function LazyRow({ children, id }: { children: React.ReactNode; id?: string }) {
  const box = useRef<HTMLDivElement>(null);
  const [near, setNear] = useState(false);
  useEffect(() => {
    const el = box.current;
    if (!el || near) return;
    if (typeof IntersectionObserver === "undefined") { setNear(true); return; }
    const seen = new IntersectionObserver((entries) => {
      if (entries.some((e) => e.isIntersecting)) { setNear(true); seen.disconnect(); }
    }, { rootMargin: "800px 0px" });
    seen.observe(el);
    return () => seen.disconnect();
  }, [near]);
  return <div ref={box} id={id} className={near ? undefined : "rail-placeholder"}>{near ? children : null}</div>;
}

/** Whether a sideways row can still go back / forward (its arrows go dark at an end), and its direction. RTL rows
 *  scroll to negative scrollLeft (0 at their start, on the right), LTR ones to positive. Re-read on scroll and resize. */
function useRowEnds(row: React.RefObject<HTMLDivElement | null>, count: number): { back: boolean; forward: boolean; rtl: boolean } {
  const [ends, setEnds] = useState({ back: false, forward: false, rtl: false });
  useEffect(() => {
    const el = row.current;
    if (!el) return;
    const read = () => {
      const max = el.scrollWidth - el.clientWidth;
      const x = el.scrollLeft;
      const rtl = getComputedStyle(el).direction === "rtl";
      const gone = rtl ? -x : x; // how far along the row, either direction
      const room = { back: gone > 2, forward: gone < max - 2, rtl };
      setEnds((was) => (was.back === room.back && was.forward === room.forward && was.rtl === room.rtl ? was : room));
    };
    read();
    el.addEventListener("scroll", read, { passive: true });
    const sized = new ResizeObserver(read);
    sized.observe(el);
    return () => { el.removeEventListener("scroll", read); sized.disconnect(); };
  }, [row, count]);
  return ends;
}

/** A sideways row of cards: a random 12 of the row's pool (undefined: still loading). ``to``: the page of all its
 *  events, which the title opens in a new tab (the owner's ask, 15.12.2026). */
export function Rail({ title, sub, pool, rail, art, to }: { title: string; sub: string; pool: EventSummary[] | undefined; rail?: string; art?: string; to?: string }) {
  const row = useRef<HTMLDivElement>(null);
  const he = useT().lang === "he"; // the arrows' spoken names: a screen reader read "‹" / "›" (1.12.2026)
  const shown = useWeb().home_row_events;
  // Shuffled once per visit: a fresh copy replacing the stored one doesn't reshuffle the row under the visitor.
  // A stored copy may be days old, so events already over are dropped.
  const loaded = !!pool;
  // A fresh copy with a newly pinned event reshuffles once, so the pin shows without waiting for the next visit.
  const pins = (pool ?? []).filter((e) => e.pinned).map((e) => e.id).join();
  const items = useMemo(() => {
    const now = Date.now();
    // No end time: over 3 hours after the start (the server's retention.assumed_duration_hours), not at the start;
    // a place without hours ("open today" from 00:00) at the day's end.
    const over = (e: EventSummary) => (e.end_at ? Date.parse(e.end_at) : Date.parse(e.start_at!) + (e.place ? 24 : 3) * 3600_000);
    const list = (pool ?? []).filter((e) => !e.start_at || over(e) > now);
    // The new-films row keeps the server's order, the newest release first (home_rails.films); the others shuffle.
    if (!list.some((e) => e.released)) for (let i = list.length - 1; i > 0; i--) {
      const j = Math.floor(Math.random() * (i + 1));
      [list[i], list[j]] = [list[j], list[i]];
    }
    return [...list.filter((e) => e.pinned), ...list.filter((e) => !e.pinned)].slice(0, shown); // pinned first, always shown
  }, [loaded, pins, shown]); // eslint-disable-line react-hooks/exhaustive-deps
  const ends = useRowEnds(row, items.length);
  if (loaded && items.length < 3) return null;
  // › is always "the next cards", as a swipe toward it shows them: in Hebrew a swipe to the right brings the next
  // cards in from the left, so › moves the row on in both languages, ‹ back (they were swapped in Hebrew, 1.12.2026).
  const scroll = (forward: boolean) => {
    const el = row.current;
    if (el) el.scrollBy({ left: (forward === ends.rtl ? -1 : 1) * el.clientWidth, behavior: "smooth" });
  };
  return (
    <section className={art ? `trending holiday-art art-${art}` : "trending"}>
      <div className="trending-head" style={art ? { "--art": `url(/holidays/${art}.webp)` } as React.CSSProperties : undefined}>
        <div>
          <h2>{to ? <a href={to} target="_blank" rel="noopener">{title} <span aria-hidden>↗</span></a> : title}</h2>
          <p>{sub}</p>
        </div>
        <div className="trending-nav">
          <RailPinButton rail={rail} />
          <button onClick={() => scroll(false)} aria-label={he ? "הקודמים" : "Previous"} disabled={!ends.back}>‹</button>
          <button onClick={() => scroll(true)} aria-label={he ? "הבאים" : "Next"} disabled={!ends.forward}>›</button>
        </div>
      </div>
      <div className="trending-row" ref={row}>
        {loaded ? items.map((e) => <RailCard key={e.id} e={e} rail={rail} />) : <CardSkeletons n={4} />}
      </div>
    </section>
  );
}

/** Genres, cities, artists and venues matching the search text, under the box while typing. Artists and
 *  venues come from the server (/search/suggest: a few names per keystroke, matched in any spelling,
 *  "omer adam" suggests עומר אדם) instead of the full name index (~450KB) in the browser; genres and
 *  cities from the page's own /categories, already loaded. */
function Suggestions({ q }: { q: string }) {
  const { t, lang } = useT();
  const cats = useCategories().data;
  const text = q.trim().toLocaleLowerCase();
  const found = useSuggest(q.trim()).data;
  const world = useCitiesIndex(lang, text.length >= 2).data;
  const items = useMemo(() => {
    if (text.length < 2) return [];
    // Every city page (/cities-index: Israel's and abroad's) by its name in this language, and Israel's
    // by either spelling ("kfar" finds כפר סבא on the Hebrew site); the closest names first.
    const spellings = new Map(Object.entries(CITIES).map(([slug, c]) => [`/city/${slug}`, [c.he, c.en]]));
    const everyCity = (world ?? []).flatMap((country) => country.cities
      .map((c) => ({ ...c, label: country.path === "/" ? c.name : `${c.name}, ${country.name}` })));
    const cities = bestMatches(everyCity, text, (c) => [c.name, ...(spellings.get(c.path) ?? [])], 3)
      .map((c) => ({ key: "c" + c.path, icon: "📍", label: c.label, to: c.path, n: c.events }));
    const genres = bestMatches(cats?.genres ?? [], text, (g) => [genreLabel(lang, g.value), g.value.replaceAll("_", " ")], 2)
      .map((g) => ({ key: "g" + g.value, icon: "🎵", label: genreLabel(lang, g.value), to: `/genre/${g.value}`, n: g.events }));
    return [
      ...genres,
      ...cities,
      ...(found?.artists ?? []).slice(0, 4).map((a) => ({ key: "a" + a.value, icon: "🎧", label: a.value, to: artistPath(a.value), n: a.events })),
      ...(found?.venues ?? []).slice(0, 3).map((v) => ({ key: "v" + v.value, icon: "🏛", label: v.value, to: venuePath(v.value), n: v.events })),
    ];
  }, [cats, found, world, text, lang]);
  if (!items.length) return null;
  return (
    <ul className="suggest" aria-label={t.search}>
      {items.map((i) => (
        <li key={i.key}><Link to={i.to}>
          <span aria-hidden>{i.icon}</span><b dir="auto">{i.label}</b>{i.n != null && <small>{t.results(i.n)}</small>}
        </Link></li>
      ))}
    </ul>
  );
}
