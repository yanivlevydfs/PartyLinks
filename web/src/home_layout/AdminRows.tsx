// Admin tab "שורות": each home row's views, clicks and click-through (GET /admin/api/insights/rows, the anonymous
// counters of partylinks.rail_stats), its section, and a "weak" flag (settings home_layout.row_stats). Lowering or
// removing a row is done in the config tab (home_layout.sections, home_rails.rows).
import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { STRINGS } from "../i18n";
import { call, Card } from "../pages/Admin";
import { Loader } from "../ui";

interface Counts { views: number; clicks: number }
interface RowStat { key: string; section: string; windows: Record<string, Counts>; weak: boolean; configured: boolean }
interface RowsOut { enabled: boolean; days: number; windows: number[]; min_views: number; min_ctr: number; rows: RowStat[] }

const ctr = (c: Counts | undefined) => (c && c.views ? c.clicks / c.views : -1);
const pct = (v: number) => (v < 0 ? "—" : `${(100 * v).toFixed(1)}%`);
const title = (key: string) =>
  key === "trending" ? STRINGS.he.trending : key === "holiday" ? "✡️ החג הקרוב" : STRINGS.he.rails[key as keyof typeof STRINGS.he.rails]?.[0] ?? key;

export function AdminRows() {
  const [days, setDays] = useState<number | null>(null);
  const [sort, setSort] = useState<{ col: string; desc: boolean }>({ col: "views", desc: true });
  const q = useQuery<RowsOut>({
    queryKey: ["rail-rows", days],
    queryFn: () => call(`/admin/api/insights/rows${days ? `?days=${days}` : ""}`),
    refetchInterval: 60_000,
  });
  const d = q.data;
  const win = String(d?.days ?? "");
  const rows = useMemo(() => {
    const list = [...(d?.rows ?? [])];
    const value = (r: RowStat): number | string => {
      if (sort.col === "row") return title(r.key);
      if (sort.col === "section") return r.section;
      if (sort.col === "weak") return +r.weak;
      const [kind, w] = sort.col.split(":");
      const c = r.windows[w ?? win];
      return kind === "ctr" ? ctr(c) : kind === "clicks" ? c?.clicks ?? 0 : c?.views ?? 0;
    };
    list.sort((a, b) => {
      const x = value(a), y = value(b);
      const order = typeof x === "string" ? x.localeCompare(String(y), "he") : x - (y as number);
      return sort.desc ? -order : order;
    });
    return list;
  }, [d, sort, win]);
  const head = (col: string, label: string) => (
    <th aria-sort={sort.col === col ? (sort.desc ? "descending" : "ascending") : undefined}>
      <button type="button" className="adm-btn ghost" onClick={() => setSort((s) => ({ col, desc: s.col === col ? !s.desc : true }))}>
        {label}{sort.col === col ? (sort.desc ? " ▾" : " ▴") : ""}
      </button>
    </th>
  );
  return (
    <>
      <div className="adm-bar">
        <select value={days ?? ""} onChange={(e) => setDays(e.target.value ? Number(e.target.value) : null)} aria-label="Weak over">
          <option value="">Weak over the longest window</option>
          {[7, 14, 30, 90].map((n) => <option key={n} value={n}>Weak over {n} days</option>)}
        </select>
      </div>
      {q.isError && <p className="adm-err">{String(q.error)}</p>}
      {!d ? <Loader /> : (
        <div className="adm-grid">
          <Card title={`Home rows (${d.rows.length})`} wide>
            <p className="adm-note">
              {d.enabled ? "Counting is on (home_layout.stats)." : "Counting is OFF (home_layout.stats: false): nothing new is counted."}{" "}
              A view: half of the row on screen, once a visit; a click: a card opened from it. Weak: at least {d.min_views} views
              and under {pct(d.min_ctr)} clicked, over {d.days} days. Lower or remove a row in the config tab.
            </p>
            <div className="adm-scroll">
              <table className="adm-table">
                <thead>
                  <tr>
                    {head("row", "Row")}{head("section", "Section")}
                    {d.windows.flatMap((w) => [head(`views:${w}`, `Views ${w}d`), head(`clicks:${w}`, `Clicks ${w}d`), head(`ctr:${w}`, `CTR ${w}d`)])}
                    {head("weak", "Weak")}
                  </tr>
                </thead>
                <tbody>
                  {rows.map((r) => (
                    <tr key={r.key} className={r.configured ? "" : "off"}>
                      <td><span dir="auto">{title(r.key)}</span> <small><code>{r.key}</code></small></td>
                      <td><code>{r.section}</code></td>
                      {d.windows.flatMap((w) => {
                        const c = r.windows[String(w)];
                        return [<td key={`v${w}`}>{c?.views ?? 0}</td>, <td key={`c${w}`}>{c?.clicks ?? 0}</td>, <td key={`r${w}`}>{pct(ctr(c))}</td>];
                      })}
                      <td>{r.weak ? "⚠️ weak" : ""}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>
        </div>
      )}
    </>
  );
}
