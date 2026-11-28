// The home page's rows in sections (docs/home-personalization.md): a sticky jump bar, each section's first rows, then
// "more rows like these" (the rows behind it are not drawn until it is opened). The order: arrange() over the visit's
// context, fixed when the page is drawn. Sections with nothing to show are left out.
import { useCallback, useEffect, useMemo, useRef, useState, type MouseEvent, type ReactNode } from "react";
import type { Rails } from "../api";
import { EAGER_ROWS, hasTitle, LazyRow, liveCards, MIN_CARDS, RailByKey } from "../pages/Home";
import { useT } from "../ui";
import { arrange, type Layout, type LayoutSection } from "./arrange";
import { useHomeContext } from "./context";
import { rowClicked, watchRow } from "./hits";
import { useSectionText } from "./i18n";
import { JumpBar } from "./JumpBar";
import "./home_layout.css";

const reducedMotion = () => typeof matchMedia !== "undefined" && matchMedia("(prefers-reduced-motion: reduce)").matches;

export function SectionedRails({ rails, layout }: { rails: Rails; layout: Layout }) {
  const { t } = useT();
  const { s, title } = useSectionText();
  // Rows with a title and enough cards still on, in the server's order.
  const rows = useMemo(
    () => Object.entries(rails.rails).filter(([k, pool]) => hasTitle(k, rails, t) && liveCards(pool).length >= MIN_CARDS).map(([k]) => k),
    [rails, t],
  );
  const boxes = useRef(new Map<string, HTMLElement>());
  const belowFold = useCallback((key: string) => {
    const el = boxes.current.get(key);
    return !el || el.getBoundingClientRect().top > window.innerHeight;
  }, []);
  const ctx = useHomeContext(layout, !!rails.holiday, belowFold);
  const sections = useMemo(() => (ctx ? arrange(rows, layout, ctx) : []), [rows, layout, ctx]);
  const meta = useMemo(() => new Map(layout.sections.map((x) => [x.key, x])), [layout]);
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const [focusRow, setFocusRow] = useState<string | null>(null);
  const active = useActiveSection(sections.map((x) => x.key), boxes);

  const jump = (key: string) => {
    const el = boxes.current.get(key);
    if (!el) return;
    el.scrollIntoView({ behavior: reducedMotion() ? "auto" : "smooth", block: "start" });
    el.focus({ preventScroll: true }); // a screen reader goes on from the section's heading
  };
  const toggle = (key: string, first: string | undefined) => {
    const opening = !open[key];
    setOpen((o) => ({ ...o, [key]: opening }));
    setFocusRow(opening ? first ?? null : null);
  };

  let drawn = 0; // the first rows of the page draw at once, the others as the visitor nears them
  const row = (key: string, eager = false) => {
    const pool = rails.rails[key];
    const now = drawn++ < EAGER_ROWS || eager;
    return (
      <TrackedRow key={key} rail={key} layout={layout} focus={focusRow === key}>
        <LazyRow eager={now}><RailByKey rail={key} pool={pool} rails={rails} heading="h3" /></LazyRow>
      </TrackedRow>
    );
  };

  return (
    <div className="home-sections">
      <JumpBar active={active} onJump={jump}
        items={sections.map((x) => ({ key: x.key, icon: meta.get(x.key)?.icon, title: title(meta.get(x.key) ?? { key: x.key }) }))} />
      {sections.map((sec) => {
        const m: Pick<LayoutSection, "key" | "icon" | "he" | "en"> = meta.get(sec.key) ?? { key: sec.key };
        const opened = !!open[sec.key];
        const id = `home-sec-${sec.key}`;
        return (
          <section key={sec.key} id={id} className="home-section" aria-labelledby={`${id}-h`} tabIndex={-1}
            ref={(el) => { if (el) boxes.current.set(sec.key, el); else boxes.current.delete(sec.key); }}>
            <h2 id={`${id}-h`} className="home-section-title">{m.icon && <span aria-hidden>{m.icon}</span>}{title(m)}</h2>
            {sec.shown.map((k) => row(k))}
            {opened && sec.more.map((k, i) => row(k, i === 0))}
            {sec.more.length > 0 && (
              <button type="button" className="home-more" aria-expanded={opened} aria-controls={id}
                onClick={() => toggle(sec.key, sec.more[0])}>
                {opened ? s.less : s.more(sec.more.length)}
              </button>
            )}
          </section>
        );
      })}
    </div>
  );
}

/** A row's wrapper: counts its view (hits.ts) and its cards' clicks; takes the focus when "more" just opened it. */
function TrackedRow({ rail, layout, focus, children }: { rail: string; layout: Layout; focus: boolean; children: ReactNode }) {
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => (box.current ? watchRow(box.current, rail, layout) : undefined), [rail, layout]);
  useEffect(() => { if (focus) box.current?.focus({ preventScroll: true }); }, [focus]);
  const click = (e: MouseEvent) => {
    if ((e.target as Element).closest?.(".trending-row a")) rowClicked(rail, layout);
  };
  return <div ref={box} className="home-row" tabIndex={-1} onClickCapture={click}>{children}</div>;
}

/** The section at the top of the screen (under the sticky bars), for the jump bar. */
function useActiveSection(keys: string[], boxes: React.RefObject<Map<string, HTMLElement>>): string | null {
  const [active, setActive] = useState<string | null>(null);
  const joined = keys.join();
  useEffect(() => {
    if (typeof IntersectionObserver === "undefined") return;
    const visible = new Map<string, boolean>();
    const io = new IntersectionObserver((entries) => {
      for (const e of entries) visible.set((e.target as HTMLElement).dataset.sec ?? "", e.isIntersecting);
      const first = keys.find((k) => visible.get(k));
      if (first) setActive(first);
    }, { rootMargin: "-130px 0px -55% 0px" });
    for (const k of keys) {
      const el = boxes.current?.get(k);
      if (el) { el.dataset.sec = k; io.observe(el); }
    }
    return () => io.disconnect();
  }, [joined]); // eslint-disable-line react-hooks/exhaustive-deps -- keys by value
  return active;
}
