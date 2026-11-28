// Anonymous views and clicks per home row (docs/home-personalization.md §8): a row is seen once a visit when
// `view_ratio` of it is on screen; a click is a card opened from it. One report (sendBeacon) when the page is left
// or hidden, only what is new since the last one. No id, cookie or anything about the visitor: only row keys.
import type { Layout } from "./arrange";

const URL = "/events/rails/hits";
const seen = new Set<string>(); // rows counted this visit (a remount, back from an event, doesn't count them again)
let views: string[] = [];
let clicks: string[] = [];
let max = 150;
let listening = false;

function flush() {
  if (!views.length && !clicks.length) return;
  const body = JSON.stringify({ views: views.slice(0, max), clicks: clicks.slice(0, max) });
  views = [];
  clicks = [];
  try {
    navigator.sendBeacon?.(URL, new Blob([body], { type: "application/json" }));
  } catch { /* a lost report is only a lost count */ }
}

function listen() {
  if (listening || typeof window === "undefined") return;
  listening = true;
  window.addEventListener("pagehide", flush);
  // Phones often never fire pagehide for a tab sent to the background and closed there.
  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "hidden") flush(); });
}

/** Counts the row's view once, when enough of it is on screen. Returns the clean-up. */
export function watchRow(el: Element, rail: string, layout: Layout): () => void {
  if (!layout.stats || seen.has(rail) || typeof IntersectionObserver === "undefined") return () => undefined;
  max = layout.max_keys;
  listen();
  const io = new IntersectionObserver((entries) => {
    if (!entries.some((e) => e.isIntersecting && e.intersectionRatio >= layout.view_ratio) || seen.has(rail)) return;
    seen.add(rail);
    views.push(rail);
    io.disconnect();
  }, { threshold: layout.view_ratio });
  io.observe(el);
  return () => io.disconnect();
}

/** A card of the row was opened. */
export function rowClicked(rail: string, layout: Layout) {
  if (!layout.stats) return;
  max = layout.max_keys;
  listen();
  if (clicks.length < max) clicks.push(rail);
}
