// The map's place in the address bar, so a link shows the same view: ?at=lat,lng,zoom&spot=lat,lng
// plus the filters a friend needs to see the same pins (all of them: search, when, categories, hours, places, price...).
import type { Filters } from "../store";

// Every filter that changes the pins: the link carried only when, categories and free, so a friend saw other pins
// (the region, city, price, hour or search dropped, 1.12.2026).
const LISTS = [["genre", "genres"], ["slot", "slots"], ["region", "regions"], ["area", "areas"], ["shop", "shops"]] as const;
const FLAGS = [["free", "freeOnly"], ["deal", "discountOnly"], ["coupon", "couponOnly"], ["nosoldout", "hideSoldOut"]] as const;

export interface MapLink { at: [number, number, number] | null; spot: string | null; filters: Partial<Filters> }

export function readLink(search = location.search): MapLink {
  const p = new URLSearchParams(search);
  const at = (p.get("at") ?? "").split(",").map(Number);
  const filters: Partial<Filters> = {};
  if (p.get("q")) filters.q = p.get("q")!;
  if (p.get("when")) filters.when = p.get("when")!;
  for (const [name, key] of LISTS) if (p.getAll(name).length) filters[key] = p.getAll(name);
  if (p.get("city")) filters.city = p.get("city");
  if (p.get("price")) filters.price = p.get("price")!;
  for (const [name, key] of FLAGS) if (p.get(name) === "1") filters[key] = true;
  return {
    at: at.length === 3 && at.every(Number.isFinite) ? [at[0], at[1], at[2]] : null,
    spot: /^-?\d+\.\d{4},-?\d+\.\d{4}$/.test(p.get("spot") ?? "") ? p.get("spot") : null,
    filters,
  };
}

/** Path and query of the current view (the share link; also kept in the address bar while browsing). */
export function linkPath(center: { lat: number; lng: number }, zoom: number, spot: string | null, f: Filters): string {
  const p = new URLSearchParams();
  p.set("at", `${center.lat.toFixed(4)},${center.lng.toFixed(4)},${Math.round(zoom)}`);
  if (spot) p.set("spot", spot);
  if (f.q) p.set("q", f.q);
  if (f.when !== "all") p.set("when", f.when);
  for (const [name, key] of LISTS) for (const v of f[key]) p.append(name, v);
  if (f.city) p.set("city", f.city);
  if (f.price) p.set("price", f.price);
  for (const [name, key] of FLAGS) if (f[key]) p.set(name, "1");
  return `${location.pathname}?${p}`;
}
