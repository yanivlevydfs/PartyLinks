import { useEffect, useMemo, useRef, useState } from "react";
import { CityBar } from "../city/CityBar";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import { ForYouRow } from "../alerts/ForYouRow";
import { holidayWhen, useCategories, useCitiesIndex, useEvents, useHolidays, useLandingInfo, useRails, useSuggest, type Holiday } from "../api";
import { Filters, filterParams, Relax } from "../Filters";
import { CITIES, genreLabel } from "../i18n";
import { DEFAULT_FILTERS, useStore, type Filters as FilterState } from "../store";
import { artistPath, CardSkeletons, EventGrid, GridLoading, Hero, Related, useT, useTitle, venuePath } from "../ui";
import type { EventSummary } from "../types";
import { Quiz } from "./Quiz";
import { RailPinButton } from "../home_pins/PinButtons";
import { RailCard } from "../home_pins/RailCard";
import { useWeb } from "../site_params/useWeb";
import { liveEvents, MIN_ROW, rowAnchor, useRowFilter } from "../row_filter/RowFilter";

// Regions with a /region/<key> page (seo.py REGION_NAMES); Tel Aviv and Eilat are city pages.
const REGION_PAGES = ["gush_dan", "sharon", "jerusalem", "haifa", "galilee", "negev"];
// /price/<slug> pages of the price bands (seo.py PRICE_PAGES).
const PRICE_PAGES: Record<string, string> = { "under-50": "u50", "50-150": "50_150", "150-300": "150_300", "300-plus": "300p" };

/** The landing URL that shows exactly these filters (/genre/techno, /city/tel-aviv/tonight, /region/sharon...), else "/". */
export function landingPath(f: FilterState, holidays: Holiday[] = []): string {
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
    : f.city ? Object.keys(CITIES).find((k) => CITIES[k].he === f.city) : !f.regions.length ? "" : undefined;
  const when = f.when === "all" ? "" : f.when === "tonight" || f.when === "weekend" ? f.when : undefined;
  if (where === undefined || when === undefined || f.genres.length > 1) return "/";
  if (where) return f.genres.length && when ? "/" : `/city/${where}` + (when ? `/${when}` : f.genres.length ? `/${f.genres[0]}` : "");
  if (f.genres.length) return `/genre/${f.genres[0]}` + (when ? `/${when}` : "");
  return when ? `/${when}` : "/";
}

// Landing routes (/tonight, /weekend, /genre/:genre[/tonight|weekend], /city/:city) are the home page with its filters preset;
// the server renders the same URLs with their own title, description and FAQ for crawlers.
export default function Home({ landing }: { landing?: "now" | "tonight" | "weekend" | "genre" | "city" | "region" | "price" | "holiday" }) {
  const { t, lang } = useT();
  const set = useStore((s) => s.setFilters);
  const f = useStore((s) => s.filters);
  const cats = useCategories().data;
  const { genre, when, city, sub, region, band, holiday: holidayKey } = useParams();
  const holidays = useHolidays().data?.holidays;
  const holiday = landing === "holiday" ? holidays?.find((h) => h.key === holidayKey) : undefined;
  const cityWhen = sub === "tonight" || sub === "weekend" ? sub : undefined;
  // Info from the server: title, intro, related links, and the names of a town that is not in CITIES.
  const info = useLandingInfo(useLocation().pathname, lang).data;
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
      genres: landing === "genre" && genre ? [genre] : sub && !cityWhen ? [sub] : [],
      regions: landing === "region" && region ? [region.replace("-", "_")] : [],
      price: landing === "price" && band ? PRICE_PAGES[band] ?? "" : "",
    });
  }, [landing, genre, when, city, sub, region, band, set, cityWhen]); // cityWhen: from sub, a plain string
  // /city/:city: the city's region comes with the categories (Tel Aviv's is known: the target city, as landingPath).
  const cityRegion = cityName && (city === "tel-aviv" ? "tel_aviv" : cats?.cities.find((c) => c.value === cityName.he)?.area);
  // The list waits for the city's whole filter (its name, its region): a list fetched for half of it would be
  // replaced under the reader a moment later (a big layout shift).
  const cityPending = (landing === "city" && (!cityName || (!cityRegion && !cats)))
    || (landing === "holiday" && !holiday && !holidays); // a holiday's list waits for its dates too
  useEffect(() => {
    if (cityName) set({ regions: cityRegion ? [cityRegion] : [], areas: [], city: cityRegion === "tel_aviv" ? null : cityName.he });
  }, [cityName, cityRegion, set]);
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
    const path = landingPath(f, holidays);
    if (path === pathname) return;
    useStore.getState().setPreset(false); // the target page keeps these filters instead of resetting them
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
  useTitle(landing ? heading : undefined);
  // Back on "/" from a landing address (a filter dropped): the site's own title again, as the server sends it.
  useEffect(() => {
    if (!landing) document.title = lang === "he" ? "SPOTX · כל האירועים בישראל" : "SPOTX · Every event in Israel";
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
  // Everything on the site: the quiz's own unfiltered query, so the cache answers it, no extra request.
  const all = useEvents(filterParams({ ...DEFAULT_FILTERS, sort: f.sort })).data?.pages[0]?.total;
  const again = () => {
    set({ ...DEFAULT_FILTERS, sort: f.sort });
    useStore.getState().setQuizDone(false);
  };

  return (
    <>
      <Hero title={quiz ? t.quiz.title : heading} className={quiz ? "hero-quiz" : undefined}>
        {quiz && !!all && <p className="hero-pitch"><b>{all.toLocaleString(t.locale)}</b> {t.quiz.pitch}</p>}
        {/* Suggestions stay open while focus is anywhere in the box (Tab into them), close on leaving or Escape. */}
        <div className="search-box" onFocus={() => setSuggest(true)} onKeyDown={(e) => e.key === "Escape" && setSuggest(false)}
          onBlur={(e) => !e.currentTarget.contains(e.relatedTarget as Node | null) && setSuggest(false)}>
          <input className="search" type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder={t.search} aria-label={t.search} />
          {suggest && <Suggestions q={q} />}
        </div>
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
            {landing && info?.intro && <p className="landing-intro">{info.intro}</p>}
            {landing === "city" && <CityBar />}
            <Filters />
            {/* A search keeps its results right under the filters. */}
            {!f.q && <ForYouRow />}
            {/* Nothing found: a close name to try, and what is hot meanwhile instead of an empty page. */}
            {cityPending ? <GridLoading />
              : <EventGrid params={filterParams(f)} empty={(page) => <><Relax didYouMean={page?.did_you_mean} />{f.q && <Trending />}</>} />}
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
  const holiday = q.data?.holiday;
  // Each row's title and line (a row without one is not shown), and its cards still to come, for the row filter.
  const info = useMemo(() => Object.entries(q.data?.rails ?? {}).slice(0, rows).flatMap(([key, pool]) => {
    const head: readonly [string, string] | undefined = key === "trending" ? [t.trending, t.trendingSub]
      : key === "holiday" ? (holiday ? [t.holidayRail(holiday[lang]), t.holidayRailSub] : undefined) : t.rails[key];
    return head ? [{ key, title: head[0], sub: head[1], pool, live: liveEvents(pool).length }] : [];
  }), [q.data, rows, t, holiday, lang]);
  const pick = useRowFilter(info, q.data?.themes, q.data?.row_themes);
  if (q.isPending) return <>{filter && pick.panel}<Rail title={t.trending} sub={t.trendingSub} pool={undefined} /></>;
  const art = q.data?.art ?? {}; // a row's banner, from the server (home_rails.rows[].art, holiday_pages.art)
  // The first rows draw at once; each later one only as the visitor scrolls near it (~100 rows of 12 cards
  // drawn together made the home page slow, 28.11.2026). The row filter (row_filter) leaves the rows it picks.
  const shown = filter ? info.filter((x) => pick.shown.has(x.key)) : info;
  return <>
    {filter && pick.panel}
    {shown.map(({ key, title, sub, pool }, i) => {
      const row = <Rail rail={key} title={title} sub={sub} pool={pool} art={art[key]} />;
      return (
        <div key={key} id={rowAnchor(key)} tabIndex={-1} className="rowf-target">
          {i < EAGER_ROWS ? row : <LazyRow>{row}</LazyRow>}
        </div>
      );
    })}
    {filter && pick.fab}
  </>;
}

const EAGER_ROWS = 6;

/** Its row only once it is near the screen (a row's height of room until then, so the page doesn't jump). */
function LazyRow({ children }: { children: React.ReactNode }) {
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
  return <div ref={box} className={near ? undefined : "rail-placeholder"}>{near ? children : null}</div>;
}

/** A sideways row of cards: a random 12 of the row's pool (undefined: still loading). */
export function Rail({ title, sub, pool, rail, art }: { title: string; sub: string; pool: EventSummary[] | undefined; rail?: string; art?: string }) {
  const row = useRef<HTMLDivElement>(null);
  const shown = useWeb().home_row_events;
  // Shuffled once per visit: a fresh copy replacing the stored one doesn't reshuffle the row under the visitor.
  // A stored copy may be days old, so events already over are dropped.
  const loaded = !!pool;
  // A fresh copy with a newly pinned event reshuffles once, so the pin shows without waiting for the next visit.
  const pins = (pool ?? []).filter((e) => e.pinned).map((e) => e.id).join();
  const items = useMemo(() => {
    const list = liveEvents(pool ?? []);
    // The new-films row keeps the server's order, the newest release first (home_rails.films); the others shuffle.
    if (!list.some((e) => e.released)) for (let i = list.length - 1; i > 0; i--) {
      const j = Math.floor(Math.random() * (i + 1));
      [list[i], list[j]] = [list[j], list[i]];
    }
    return [...list.filter((e) => e.pinned), ...list.filter((e) => !e.pinned)].slice(0, shown); // pinned first, always shown
  }, [loaded, pins, shown]); // eslint-disable-line react-hooks/exhaustive-deps
  if (loaded && items.length < MIN_ROW) return null;
  const scroll = (dir: number) => row.current?.scrollBy({ left: dir * row.current.clientWidth, behavior: "smooth" });
  return (
    <section className={art ? `trending holiday-art art-${art}` : "trending"}>
      <div className="trending-head" style={art ? { "--art": `url(/holidays/${art}.webp)` } as React.CSSProperties : undefined}>
        <div>
          <h2>{title} <span aria-hidden>↗</span></h2>
          <p>{sub}</p>
        </div>
        <div className="trending-nav">
          <RailPinButton rail={rail} />
          <button onClick={() => scroll(-1)} aria-label="‹">‹</button>
          <button onClick={() => scroll(1)} aria-label="›">›</button>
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
    // by either spelling ("kfar" finds כפר סבא on the Hebrew site); names starting with the text first.
    const other = new Set(Object.entries(CITIES).filter(([, c]) => c.he.includes(q.trim()) || c.en.toLowerCase().includes(text)).map(([slug]) => `/city/${slug}`));
    const cities = (world ?? []).flatMap((country) => country.cities
      .filter((c) => c.name.toLocaleLowerCase().includes(text) || other.has(c.path))
      .map((c) => ({ ...c, label: country.path === "/" ? c.name : `${c.name}, ${country.name}` })))
      .sort((a, b) => +b.name.toLocaleLowerCase().startsWith(text) - +a.name.toLocaleLowerCase().startsWith(text) || b.events - a.events)
      .slice(0, 3)
      .map((c) => ({ key: "c" + c.path, icon: "📍", label: c.label, to: c.path, n: c.events }));
    const genres = (cats?.genres ?? []).filter((g) => genreLabel(lang, g.value).toLocaleLowerCase().includes(text) || g.value.replace("_", " ").includes(text))
      .slice(0, 2).map((g) => ({ key: "g" + g.value, icon: "🎵", label: genreLabel(lang, g.value), to: `/genre/${g.value}`, n: g.events }));
    return [
      ...genres,
      ...cities,
      ...(found?.artists ?? []).slice(0, 4).map((a) => ({ key: "a" + a.value, icon: "🎧", label: a.value, to: artistPath(a.value), n: a.events })),
      ...(found?.venues ?? []).slice(0, 3).map((v) => ({ key: "v" + v.value, icon: "🏛", label: v.value, to: venuePath(v.value), n: v.events })),
    ];
  }, [cats, found, world, text, q, lang]);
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
