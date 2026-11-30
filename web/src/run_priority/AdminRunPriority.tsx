// Admin "priority" tab: every scanner's run priority (high / mid / low) and the live run queue
// (partylinks/run_priority). A level set here is a config override, applied at once in both processes.
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { Loader } from "../ui";
import { call } from "../pages/Admin";
import "./runPriority.css";

type Level = "high" | "mid" | "low";
interface SourceRow { name: string; enabled: boolean; level: Level; file_level: Level | null; overridden: boolean }
interface Waiting { source: string; level: Level; effective: Level; trigger: string; waited_seconds: number }
interface Queue { slots: number; running: Record<Level, number>; waiting: Waiting[] }
interface Policy {
  enabled: boolean; default: Level; max_running: Partial<Record<Level, number>>; reserved_slots: Partial<Record<Level, number>>;
  aging_minutes: number; aging_top: Level; warn_wait_minutes: number; first_triggers: string[];
}
interface View { levels: Level[]; default: Level; policy: Policy; sources: SourceRow[]; queue: Queue | null; queue_error: string | null }
interface Saved extends View { version: number; applied: boolean; reason?: string }

const KEY = ["run-priority"];
const minutes = (s: number) => (s < 60 ? `${s} s` : `${Math.round(s / 60)} min`);
const caps = (m: Partial<Record<Level, number>>) => Object.entries(m).map(([k, v]) => `${k}: ${v}`).join(", ") || "none";

export function AdminRunPriority() {
  const qc = useQueryClient();
  const view = useQuery({ queryKey: KEY, queryFn: () => call<View>("/admin/api/run-priority"), refetchOnWindowFocus: false });
  const [filter, setFilter] = useState<"all" | Level>("all");
  const [busy, setBusy] = useState<string | null>(null);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);

  const rows = useMemo(
    () => (view.data?.sources ?? []).filter((s) => filter === "all" || s.level === filter),
    [view.data, filter],
  );

  const setLevel = async (name: string, level: Level | null) => {
    setBusy(name); setMsg(null);
    try {
      const r = await call<Saved>(`/admin/api/run-priority/${encodeURIComponent(name)}`, { method: "PUT", body: JSON.stringify({ level }) });
      qc.setQueryData(KEY, r);
      await qc.invalidateQueries({ queryKey: ["config-overrides"] });
      setMsg({ ok: r.applied, text: `${name}: ${level ?? "back to settings.yaml"} · version #${r.version} · ${r.applied ? "applied now" : `saved, not applied yet: ${r.reason}`}` });
    } catch (e) {
      setMsg({ ok: false, text: `${name}: ${(e as Error).message}` });
    } finally {
      setBusy(null);
    }
  };

  if (view.isError) return <p className="adm-err">{String(view.error)}</p>;
  if (!view.data) return <Loader />;
  const v = view.data;
  const count = (lv: Level) => v.sources.filter((s) => s.level === lv).length;

  return (
    <div className="adm-config rp">
      <h3>Scan priority</h3>
      <p className="adm-note">
        A free run slot goes to the waiting scan of the highest level; one level waits in arrival order. Admin / API runs go first
        ({v.policy.first_triggers.join(", ") || "none"}). Caps per level: {caps(v.policy.max_running)}. Slots kept free: {caps(v.policy.reserved_slots)}.
        Aging: {v.policy.aging_minutes ? `one level up per ${v.policy.aging_minutes} min waited, at most to ${v.policy.aging_top}` : "off"}.
        {!v.policy.enabled && <b> Priority is off: first come, first served.</b>} Rules: <code>run_priority</code> in the config tab.
      </p>

      <h3>Run queue now</h3>
      {v.queue ? (
        <>
          <p className="adm-note">
            {Object.values(v.queue.running).reduce((a, b) => a + b, 0)} of {v.queue.slots} slots busy
            ({v.levels.map((lv) => `${lv} ${v.queue!.running[lv] ?? 0}`).join(" · ")}), {v.queue.waiting.length} waiting.
          </p>
          {v.queue.waiting.length > 0 && (
            <table className="adm-table">
              <thead><tr><th>#</th><th>Source</th><th>Level</th><th>Trigger</th><th>Waiting</th></tr></thead>
              <tbody>
                {v.queue.waiting.map((w, i) => (
                  <tr key={w.source}>
                    <td>{i + 1}</td><td>{w.source}</td>
                    <td><span className={`rp-chip ${w.level}`}>{w.level}</span>{w.effective !== w.level && <> → <span className={`rp-chip ${w.effective}`}>{w.effective}</span></>}</td>
                    <td>{w.trigger}</td><td>{minutes(w.waited_seconds)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </>
      ) : <p className="adm-warn">The run queue is not available now{v.queue_error ? `: ${v.queue_error}` : ""}.</p>}

      <h3>Sources</h3>
      <div className="adm-bar">
        <select value={filter} onChange={(e) => setFilter(e.target.value as "all" | Level)} aria-label="Level">
          <option value="all">All levels ({v.sources.length})</option>
          {v.levels.map((lv) => <option key={lv} value={lv}>{lv} ({count(lv)})</option>)}
        </select>
        <button className="adm-btn ghost" onClick={() => qc.invalidateQueries({ queryKey: KEY })} disabled={busy !== null}>Refresh</button>
      </div>
      {msg && <p className={msg.ok ? "adm-ok" : "adm-warn"}>{msg.text}</p>}
      <table className="adm-table">
        <thead><tr><th>Source</th><th>Level</th><th>settings.yaml</th><th /></tr></thead>
        <tbody>
          {rows.map((s) => (
            <tr key={s.name} className={s.enabled ? undefined : "rp-off"}>
              <td>{s.name}{!s.enabled && " (off)"}</td>
              <td>
                <div className="rp-levels" role="radiogroup" aria-label={`${s.name} priority`}>
                  {v.levels.map((lv) => (
                    <button
                      key={lv} role="radio" aria-checked={s.level === lv}
                      className={`rp-chip ${lv}${s.level === lv ? " on" : ""}`}
                      onClick={() => s.level !== lv && setLevel(s.name, lv)} disabled={busy !== null}
                    >{lv}</button>
                  ))}
                </div>
              </td>
              <td>{s.file_level ?? `${v.default} (default)`}</td>
              <td>{s.overridden && <button className="adm-btn ghost" onClick={() => setLevel(s.name, null)} disabled={busy !== null}>Back to file</button>}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
