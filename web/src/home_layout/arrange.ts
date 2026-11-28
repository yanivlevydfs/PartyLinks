// The home page's sections in order: one pure function over the rows on hand, the server's layout (the same for
// every visitor: /events/rails `layout`, settings home_layout) and the visit's context (context.ts).
// docs/home-personalization.md §4.3, §6. No profile yet (phase 3).

export interface LayoutSection { key: string; rows: string[]; show: number; icon?: string; he?: string | null; en?: string | null }
export interface ContextRule { key: string; days?: string[]; from_hour: number; to_hour: number; sections?: string[]; rows?: string[] }
export interface Layout {
  sections: LayoutSection[];
  default_section: string;
  lead_section?: string | null;
  holiday_first: boolean;
  holiday_section: string;
  holiday_rows?: string[];
  region_section: string;
  region_rows?: Record<string, string>;
  regions?: Record<string, [number, number, number, number][]>;
  region_keep_hours: number;
  context?: ContextRule[];
  timezone: string;
  stats: boolean;
  view_ratio: number;
  max_keys: number;
}

/** The visit: the hour and weekday in the layout's time zone (Israel), the day before (a rule past midnight
 *  belongs to the evening it started), a holiday near, and the visitor's region (none unless already allowed).
 *  `regionLate`: the region came after the page was drawn: it orders only its own section's rows. */
export interface Ctx { hour: number; day: string; prevDay: string; holiday: boolean; region: string | null; regionLate?: boolean }

export interface ArrangedSection { key: string; shown: string[]; more: string[]; hiddenCount: number }

/** Does the rule hold now? from_hour > to_hour wraps past midnight: its small hours count as the day before. */
export function ruleHolds(rule: ContextRule, ctx: Ctx): boolean {
  const wraps = rule.from_hour > rule.to_hour;
  const inHours = wraps ? ctx.hour >= rule.from_hour || ctx.hour < rule.to_hour : ctx.hour >= rule.from_hour && ctx.hour < rule.to_hour;
  if (!inHours) return false;
  const day = wraps && ctx.hour < rule.to_hour ? ctx.prevDay : ctx.day;
  return !rule.days?.length || rule.days.includes(day);
}

/** `rows`: the row keys that have something to show, in the server's order. Every one of them lands in exactly
 *  one section (its own, else default_section); a section with none is left out. Same input, same output. */
export function arrange(rows: string[], layout: Layout, ctx: Ctx): ArrangedSection[] {
  const have = new Set(rows);
  const sectionOf = new Map<string, string>();
  for (const s of layout.sections) for (const r of s.rows) if (!sectionOf.has(r)) sectionOf.set(r, s.key);
  const known = new Set(layout.sections.map((s) => s.key));
  const fallback = known.has(layout.default_section) ? layout.default_section : layout.sections[layout.sections.length - 1]?.key;
  const members = new Map<string, string[]>(layout.sections.map((s) => [s.key, s.rows.filter((r) => have.has(r))]));
  for (const r of rows) if (!sectionOf.has(r) && fallback) members.get(fallback)!.push(r); // unplaced: in the server's order

  // Rows that lead their section: the holiday's, then the rules' that hold, then the region's.
  const rules = (layout.context ?? []).filter((c) => ruleHolds(c, ctx));
  const holidayRows = (layout.holiday_rows ?? []).filter((r) => have.has(r));
  const holiday = ctx.holiday || holidayRows.length > 0;
  const regionRow = ctx.region ? layout.region_rows?.[ctx.region] : undefined;
  const lead = [...(holiday ? holidayRows : []), ...rules.flatMap((c) => c.rows ?? []), ...(regionRow ? [regionRow] : [])];

  // Sections: the lead one, the holiday's, the rules' in their order, the region's (unless it came late), the rest.
  const order: string[] = [];
  const add = (key: string | null | undefined) => { if (key && known.has(key) && !order.includes(key)) order.push(key); };
  add(layout.lead_section);
  if (holiday && layout.holiday_first) add(layout.holiday_section);
  for (const c of rules) for (const s of c.sections ?? []) add(s);
  if (regionRow && !ctx.regionLate) add(layout.region_section);
  for (const s of layout.sections) add(s.key);

  const shows = new Map(layout.sections.map((s) => [s.key, s.show]));
  return order.flatMap((key) => {
    const list = members.get(key) ?? [];
    if (!list.length) return [];
    const first = lead.filter((r, i) => list.includes(r) && lead.indexOf(r) === i);
    const sorted = [...first, ...list.filter((r) => !first.includes(r))];
    const show = shows.get(key) ?? sorted.length;
    return [{ key, shown: sorted.slice(0, show), more: sorted.slice(show), hiddenCount: 0 }];
  });
}
