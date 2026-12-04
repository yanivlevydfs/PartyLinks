import { useRef, useState, type CSSProperties, type PointerEvent, type ReactNode } from "react";
import { useNavigate } from "react-router-dom";
import { SaveAlertButton } from "../alerts/SaveAlertButton";
import { useAlertText } from "../alerts/i18n";
import { useCategories, useEvents } from "../api";
import { Calendar, filterParams, GenrePicker, MOBILE, toggle, useMedia, whenText } from "../Filters";
import { DEFAULT_FILTERS, useStore, type Filters } from "../store";
import { byName, eventPath, label, Loader, today, tomorrow, TZ, useT } from "../ui";
import { Weather } from "../Weather";
import { locate as findMe } from "../filter_scope/NearMe";

const SLOT_ICONS: Record<string, string> = { morning: "☀️", afternoon: "🌤️", evening: "🌆", night: "🌙" };
const STEPS = 5;

/** The query of a draft, without the sort (facets don't care, so their cache stays shared). */
function query(f: Filters) {
  const { sort: _, ...params } = filterParams(f);
  return params;
}

/**
 * "Where to?": when, where, vibe, time, budget. Each question only offers what the earlier answers left
 * (its options are the facets of the matching events, busiest first, with counts), and the button
 * says how many events the answers so far add up to. The last answer opens that list.
 */
export function Quiz() {
  const { t, lang } = useT();
  const q = t.quiz;
  const alertText = useAlertText();
  const navigate = useNavigate();
  const [step, setStep] = useState(0);
  const [d, setD] = useState<Filters>(() => ({ ...DEFAULT_FILTERS, sort: useStore.getState().filters.sort }));
  const patch = (p: Partial<Filters>) => setD((cur) => ({ ...cur, ...p }));
  const [calOpen, setCalOpen] = useState(false);
  const [geo, setGeo] = useState<"idle" | "busy" | "fail" | { place: string }>("idle");

  // The answers before this step: its options never shrink because of its own picks.
  const before = { ...DEFAULT_FILTERS, when: step > 0 ? d.when : "all",
    ...(step > 1 && { regions: d.regions, city: d.city }), ...(step > 2 && { genres: d.genres }) };
  const catsQuery = useCategories(query(before));
  const cats = catsQuery.data;
  const dateCount = new Map((cats?.dates ?? []).map((f) => [f.value, f.events]));
  // null: still loading (a tile shows the loader in its count, never a count that appears later or a "0");
  // undefined: the request failed (no count, the tile stays usable), not a loader forever.
  const catsWait = catsQuery.isPending ? null : undefined;
  const weekend = useEvents(filterParams({ ...d, when: "weekend" }));
  const weekendTotal = weekend.isPending ? null : weekend.data?.pages[0]?.total;
  const dayCount = (v: string) => (cats ? dateCount.get(v) : catsWait);
  // Same query as the result grid: the list is already loaded when the last answer opens it.
  const resultsQuery = useEvents(filterParams(d));
  const results = resultsQuery.data?.pages[0];
  // null: the count's place holds the loader; undefined: no count (step 0, or the request failed).
  const total = step > 0 && resultsQuery.isPending ? null : step > 0 ? results?.total : undefined;
  // Unfiltered count, the home grid's own query: shows the answers narrowed the list, nothing went missing.
  const all = useEvents(filterParams({ ...DEFAULT_FILTERS, sort: d.sort })).data?.pages[0]?.total;

  // Phones: the questions after the date open in a bottom sheet (a modal dialog, above the tab bar).
  const mobile = useMedia(MOBILE);
  const sheet = useRef<HTMLDialogElement>(null);
  const [drag, setDrag] = useState(0); // how far the sheet is being dragged down
  const openSheet = () => { if (sheet.current && !sheet.current.open) sheet.current.showModal(); };
  const closeSheet = () => sheet.current?.open && sheet.current.close();
  const sheetClosed = () => { setStep(0); setCalOpen(false); setDrag(0); };

  const finish = (f: Filters = d) => {
    closeSheet();
    useStore.getState().setFilters(f);
    useStore.getState().setQuizDone(true);
    scrollTo({ top: 0 });
  };
  const next = () => (step < STEPS - 1 ? setStep(step + 1) : finish());
  // On a phone the dates live in the strip, so going back from the first question closes the sheet.
  const back = () => (mobile && step === 1 ? closeSheet() : setStep(step - 1));
  const pickWhen = (when: string) => {
    patch({ when }); setCalOpen(false); setStep(1);
    if (mobile) { navigator.vibrate?.(8); openSheet(); }
  };

  // Sideways swipe in the sheet: forward (toward the reading end: left in Hebrew) or back. Not on the calendar.
  const swipe = useRef<{ x: number; y: number } | null>(null);
  const swipeStart = (e: PointerEvent) => {
    swipe.current = (e.target as Element).closest(".quiz-cal") ? null : { x: e.clientX, y: e.clientY };
  };
  const swipeEnd = (e: PointerEvent) => {
    const s = swipe.current;
    swipe.current = null;
    if (!s) return;
    const dx = e.clientX - s.x, dy = e.clientY - s.y;
    if (Math.abs(dx) < 60 || Math.abs(dx) < Math.abs(dy) * 1.5) return;
    const forward = lang === "he" ? dx > 0 : dx < 0;
    if (forward) { if (step < STEPS - 1 && total !== 0) setStep(step + 1); }
    else if (step > 0) back();
  };
  // Dragging the sheet's top down: past 90px it closes, short of that it springs back.
  const dragFrom = useRef<number | null>(null);
  const dragStart = (e: PointerEvent) => {
    if ((e.target as Element).closest("button")) return;
    dragFrom.current = e.clientY;
    e.currentTarget.setPointerCapture(e.pointerId);
  };
  const dragMove = (e: PointerEvent) => dragFrom.current != null && setDrag(Math.max(0, e.clientY - dragFrom.current));
  const dragEnd = () => {
    if (dragFrom.current == null) return;
    dragFrom.current = null;
    if (drag > 90) closeSheet(); else setDrag(0);
  };
  // As the home filter's calendar: a first day waits for "next" or a second click (same day or a later one).
  const pickDay = (v: string, done: boolean) => {
    const when = v === today() ? "tonight" : v;
    if (done) pickWhen(when); else patch({ when });
  };
  const surprise = () => {
    const items = results?.items ?? [];
    if (items.length) navigate(eventPath(items[Math.floor(Math.random() * items.length)]));
  };

  const locate = async () => {
    setGeo("busy");
    const where = await findMe();
    if (!where?.region) return setGeo("fail");
    patch({ regions: [where.region], areas: [], city: where.region === "tel_aviv" ? null : where.city });
    setGeo({ place: where.city ?? label(t.areas, where.region) });
  };

  const day = (v: string) => new Date(v + "T12:00:00Z").toLocaleDateString(t.locale, { timeZone: TZ, weekday: "long" });
  const isPicked = d.when !== "all" && ![today(), tomorrow(), "tonight", "weekend"].includes(d.when);
  const regions = byName(cats?.regions, (v) => label(t.areas, v), lang); // א-ת / A-Z, as in the filters
  // Picked options stay visible even if the facets no longer list them.
  // Until the counts are here, every time of day with the loader in its count (not an empty step that fills later).
  const slots = Object.keys(t.slots).filter((k) => !cats || d.slots.includes(k) || cats.time_slots.some((s) => s.value === k));
  const slotCount = new Map((cats?.time_slots ?? []).map((s) => [s.value, s.events]));

  const skipAll = () => finish({ ...DEFAULT_FILTERS, sort: d.sort });
  const whenTiles = (
    <>
      <Tile icon="⚡" title={q.today} sub={day(today())} n={dayCount(today())} on={d.when === "tonight"} onClick={() => pickWhen("tonight")} wx={tileWeather(evening(today()))} />
      <Tile icon="🌙" title={t.tomorrow} sub={day(tomorrow())} n={dayCount(tomorrow())} on={d.when === tomorrow()} onClick={() => pickWhen(tomorrow())} wx={tileWeather(evening(tomorrow()))} />
      <Tile icon="🎉" title={t.weekend} n={weekendTotal} on={d.when === "weekend"} onClick={() => pickWhen("weekend")} wx={tileWeather(evening(friday(), 21))} />
      <Tile icon="📅" title={q.calendar} sub={isPicked ? (d.when.includes("~") ? whenText(t, d.when) : day(d.when)) : undefined} on={isPicked || calOpen}
        onClick={() => (mobile ? (setCalOpen(true), openSheet()) : setCalOpen(!calOpen))} />
    </>
  );
  const calendar = calOpen && (
    <div className="quiz-cal">
      <Calendar value={d.when === "tonight" ? today() : d.when} counts={dateCount} onPick={pickDay} />
    </div>
  );

  const head = (
    <div className="quiz-top">
      <div className="quiz-eq" aria-hidden>
        {Array.from({ length: STEPS }, (_, i) => (
          <span key={i} className={i < step ? "done" : i === step ? "now" : ""} style={{ "--i": i } as CSSProperties} />
        ))}
      </div>
      <div className="quiz-q">
        <h2 key={step}>{q.steps[step]}</h2>
        <p>{q.hints[step]}</p>
      </div>
      {total === null && <div className="quiz-count quiz-count-wait"><Loader small /></div>}
      {total != null && (
        <div className={"quiz-count" + (total ? "" : " zero")} aria-live="polite">
          <b key={total}>{total}</b>
          <span>{total ? q.waiting : q.none}</span>
          {all != null && all > total && <small>{q.outOf(all)}</small>}
        </div>
      )}
      {mobile
        ? <button className="f-x quiz-x" onClick={closeSheet} aria-label={q.close}>✕</button>
        : <button className="quiz-skipall" onClick={skipAll}>{q.showAll}</button>}
    </div>
  );

  const body = (
    <>
      {step === 0 && (mobile ? calendar : <><div className="quiz-tiles">{whenTiles}</div>{calendar}</>)}

      {step === 1 && (
        <>
          <button className={"quiz-near" + (geo === "busy" ? " busy" : "")} onClick={locate} disabled={geo === "busy"}>
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden>
              <circle cx="12" cy="12" r="3.5" /><path d="M12 2v3M12 19v3M2 12h3M19 12h3" /><circle cx="12" cy="12" r="7.5" />
            </svg>
            {geo === "busy" ? q.locating : q.near}
          </button>
          {geo === "fail" && <p className="quiz-note">{q.noLocation}</p>}
          {typeof geo === "object" && <p className="quiz-note ok">{q.located(geo.place)}</p>}
          <div className="quiz-chips">
            <Opt on={!d.regions.length} onClick={() => patch({ regions: [], areas: [], city: null })}>{q.anywhere}</Opt>
            {regions.map((r) => (
              <Opt key={r.value} n={r.events} on={d.regions.includes(r.value)}
                onClick={() => patch({ regions: toggle(d.regions, r.value), areas: [], city: null })}>
                {label(t.areas, r.value)}
              </Opt>
            ))}
          </div>
        </>
      )}

      {step === 2 && <GenrePicker quiz cats={cats} value={d.genres} onChange={(genres) => patch({ genres })} />}

      {step === 3 && (
        <div className="quiz-tiles">
          {slots.map((k) => (
            <Tile key={k} icon={SLOT_ICONS[k] ?? "🕒"} title={label(t.slots, k)} n={cats ? slotCount.get(k) ?? 0 : catsWait}
              on={d.slots.includes(k)} onClick={() => patch({ slots: toggle(d.slots, k) })} />
          ))}
        </div>
      )}

      {step === 4 && (
        <div className="quiz-chips">
          <Opt on={!d.price} onClick={() => patch({ price: "" })}>{q.anywhere}</Opt>
          {Object.entries(t.prices).map(([k, name]) => (
            <Opt key={k} on={d.price === k} onClick={() => patch({ price: d.price === k ? "" : k })}>{name}</Opt>
          ))}
        </div>
      )}
    </>
  );

  const foot = (step > 0 || (calOpen && d.when !== "all")) && (
    <div className={"quiz-foot" + (mobile ? " f-sheet-foot" : "")}>
      {step > 0 && <button className="quiz-back" onClick={back}>{lang === "he" ? "→" : "←"} {q.back}</button>}
      {step === STEPS - 1 && !!total && <button className="quiz-skip" onClick={surprise}>{q.surprise}</button>}
      <button className="quiz-go" onClick={next} disabled={total === 0}>
        {step === STEPS - 1 ? q.go(total ?? 0) : step === 0 || picked(step, d) ? q.next : q.skip}
        <span aria-hidden>{lang === "he" ? "←" : "→"}</span>
      </button>
    </div>
  );
  // Below the footer, a quiet link: never beside "show events", where it was clicked by mistake.
  const alert = step === STEPS - 1 && <div className="quiz-alert"><SaveAlertButton filters={d} label={alertText.quizSave} /></div>;

  if (!mobile) {
    return (
      <section className="quiz" aria-label={q.title}>
        {head}
        <div className="quiz-body" key={step}>{body}</div>
        {foot}
        {alert}
      </section>
    );
  }

  // Phone: the dates as a sticky row of chips, the page's rows right under them; a date opens the other
  // questions in a bottom sheet (swipe sideways between them, drag the top down to close).
  return (
    <>
      <section className="quiz-strip" aria-label={q.title}>
        <div className="quiz-strip-row">
          {whenTiles}
          <button className="quiz-tile quiz-all" onClick={skipAll}><span className="quiz-icon" aria-hidden>✨</span><b>{q.all}</b></button>
        </div>
      </section>
      <dialog className="f-sheet quiz-sheet" ref={sheet} aria-label={q.title} onClose={sheetClosed}
        onClick={(e) => e.target === e.currentTarget && closeSheet()}
        style={drag ? { transform: `translateY(${drag}px)`, transition: "none" } : undefined}>
        <div className="quiz-grab" onPointerDown={dragStart} onPointerMove={dragMove} onPointerUp={dragEnd} onPointerCancel={dragEnd}>
          <span aria-hidden />
          {head}
        </div>
        <div className="quiz-body f-sheet-body" key={step} onPointerDown={swipeStart} onPointerUp={swipeEnd}>{body}{alert}</div>
        {foot}
      </dialog>
    </>
  );
}

// The tiles' forecast: Tel Aviv in the evening (now, once the evening has begun); the weekend's is Friday night.
const TLV = { lat: 32.08, lng: 34.78 };
// Israel's clock, whatever zone the browser is in: that day's offset ("GMT+02:00" -> "+02:00").
function evening(date: string, hour = 20): string {
  const zone = new Intl.DateTimeFormat("en", { timeZone: TZ, timeZoneName: "longOffset" })
    .formatToParts(new Date(`${date}T12:00:00Z`)).find((p) => p.type === "timeZoneName")?.value.slice(3) || "Z";
  const at = new Date(`${date}T${String(hour).padStart(2, "0")}:00:00${zone}`);
  return new Date(Math.max(at.getTime(), Date.now())).toISOString();
}
function friday(): string {
  const d = new Date(today() + "T12:00:00Z");
  d.setUTCDate(d.getUTCDate() + ((5 - d.getUTCDay() + 7) % 7));
  return d.toISOString().slice(0, 10);
}
const tileWeather = (start: string) => <Weather lat={TLV.lat} lng={TLV.lng} start={start} />;

const picked = (step: number, d: Filters) =>
  (step === 1 ? d.regions.length : step === 2 ? d.genres.length : step === 3 ? d.slots.length : d.price.length) > 0;

/** ``n``: the tile's count; null while it loads (the loader in its place), undefined for none. */
function Tile({ icon, title, sub, n, on, onClick, wx }: { icon: string; title: string; sub?: string; n?: number | null; on: boolean; onClick: () => void; wx?: ReactNode }) {
  return (
    <button className={"quiz-tile" + (on ? " on" : "")} aria-pressed={on} onClick={onClick} disabled={n === 0 && !on}>
      <span className="quiz-icon" aria-hidden>{icon}</span>
      <b>{title}</b>
      {(sub || wx) && <span className="quiz-tile-foot">{sub && <small>{sub}</small>}{wx}</span>}
      {n === null ? <em className="quiz-n-wait"><Loader small /></em> : n != null && <em>{n}</em>}
    </button>
  );
}

function Opt({ n, on, onClick, children }: { n?: number; on: boolean; onClick: () => void; children: string }) {
  return (
    <button className={"chip quiz-opt" + (on ? " on" : "")} aria-pressed={on} onClick={onClick}>
      {children}{n != null && <small>{n}</small>}
    </button>
  );
}
