// The visit's context for arrange(): the hour and day in the layout's time zone (Israel), the coming holiday, and the
// visitor's region: only when location was already allowed (navigator.permissions "granted"); the page never asks.
import { useEffect, useState } from "react";
import type { Ctx, Layout } from "./arrange";

const REGION_KEY = "spotx-region"; // {r: region key, at: ms}: consent.tsx STORAGE lists it

/** The hour (0-23) and weekday ("monday"...) at `at` in `timeZone`, and the day before. */
export function clock(timeZone: string, at: Date = new Date()): Pick<Ctx, "hour" | "day" | "prevDay"> {
  const part = (d: Date, opts: Intl.DateTimeFormatOptions) => new Intl.DateTimeFormat("en-US", { timeZone, ...opts }).format(d);
  const hour = Number(part(at, { hour: "numeric", hourCycle: "h23" })) % 24;
  const day = part(at, { weekday: "long" }).toLowerCase();
  const prevDay = part(new Date(at.getTime() - 24 * 3600_000), { weekday: "long" }).toLowerCase();
  return { hour, day, prevDay };
}

/** The region whose box (lat_min, lat_max, lng_min, lng_max) holds the point, in the layout's order. */
export function regionAt(layout: Layout, lat: number, lng: number): string | null {
  for (const [key, boxes] of Object.entries(layout.regions ?? {}))
    if (boxes.some(([a, b, c, d]) => lat >= a && lat <= b && lng >= c && lng <= d)) return key;
  return null;
}

function keptRegion(layout: Layout): string | null {
  try {
    const kept = JSON.parse(localStorage.getItem(REGION_KEY) ?? "null") as { r?: unknown; at?: unknown } | null;
    const fresh = typeof kept?.at === "number" && Date.now() - kept.at < layout.region_keep_hours * 3600_000;
    return fresh && typeof kept?.r === "string" && kept.r in (layout.region_rows ?? {}) ? kept.r : null;
  } catch { return null; }
}

function keepRegion(region: string | null) {
  try {
    if (region) localStorage.setItem(REGION_KEY, JSON.stringify({ r: region, at: Date.now() }));
    else localStorage.removeItem(REGION_KEY);
  } catch { /* full or blocked: found again next visit */ }
}

/** The region now, if the browser already lets this site read its location; null otherwise (never a prompt). */
async function grantedRegion(layout: Layout): Promise<string | null> {
  if (!navigator.permissions?.query || !navigator.geolocation || !Object.keys(layout.regions ?? {}).length) return null;
  const state = await navigator.permissions.query({ name: "geolocation" as PermissionName }).then((p) => p.state, () => "denied");
  if (state !== "granted") return null;
  return new Promise((done) => navigator.geolocation.getCurrentPosition(
    (p) => done(regionAt(layout, p.coords.latitude, p.coords.longitude)),
    () => done(null),
    { maximumAge: 30 * 60_000, timeout: 10_000, enableHighAccuracy: false },
  ));
}

/** The context, fixed once when the page is first drawn with a layout (no section moves under the reader's finger).
 *  A region found later than that is kept for the next visit and, now, only orders its own section's rows, and only
 *  while that section is still below the screen (`belowFold`). */
export function useHomeContext(layout: Layout | null | undefined, holiday: boolean, belowFold: (section: string) => boolean): Ctx | null {
  const [ctx, setCtx] = useState<Ctx | null>(() => (layout ? { ...clock(layout.timezone), holiday, region: keptRegion(layout) } : null));
  if (!ctx && layout) setCtx({ ...clock(layout.timezone), holiday, region: keptRegion(layout) }); // the layout came later
  const ready = !!ctx;
  useEffect(() => {
    if (!layout || !ready) return;
    let live = true;
    grantedRegion(layout).then((region) => {
      if (!live) return;
      keepRegion(region);
      setCtx((c) => (!c || !region || region === c.region || !belowFold(layout.region_section) ? c : { ...c, region, regionLate: true }));
    }, () => undefined);
    return () => { live = false; };
  }, [ready]); // eslint-disable-line react-hooks/exhaustive-deps -- once a visit
  return ctx;
}
