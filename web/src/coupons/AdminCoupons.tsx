// Admin tab "coupons": every community coupon, newest first. Search (code, note, store, event, user), filter
// (all / shown / hidden by the crowd's votes), edit the code or note, remove. Through the admin panel's own
// `call` (it carries the admin token when there is one).
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useDeferredValue, useState } from "react";
import { Link } from "react-router-dom";
import { call, Card, Stat, when } from "../pages/Admin";
import { eventPath, Loader, sourceName } from "../ui";
import type { MyCoupon } from "./useCoupons";
import "./coupons.css";

interface AdminCoupon extends MyCoupon {
  user_name: string | null; // null: a guest (signed out)
  user_email: string | null;
}
type Show = "all" | "shown" | "hidden";
const PAGE = 50;

const keyQuery = (c: AdminCoupon) => new URLSearchParams({ store: c.store, event_id: c.event_id, code: c.code }).toString();

export function AdminCoupons() {
  const [text, setText] = useState("");
  const q = useDeferredValue(text.trim());
  const [show, setShow] = useState<Show>("all");
  const [page, setPage] = useState(0);
  const list = useQuery({
    queryKey: ["coupons", "admin", q, show, page],
    queryFn: () => call<{ total: number; items: AdminCoupon[] }>(
      `/admin/api/coupons?${new URLSearchParams({ q, show, offset: String(page * PAGE), limit: String(PAGE) })}`,
    ),
    placeholderData: (prev) => prev,
  });
  const hidden = useQuery({
    queryKey: ["coupons", "admin", "hidden-count"],
    queryFn: () => call<{ total: number }>("/admin/api/coupons?show=hidden&limit=1"),
  });
  const pages = list.data ? Math.max(1, Math.ceil(list.data.total / PAGE)) : 1;
  return (
    <div className="adm-grid">
      <Card title="Coupons">
        <div className="adm-stats">
          <Stat label={show === "all" && !q ? "Total" : "Matching"} value={list.data?.total ?? "…"} />
          <Stat label="Hidden by votes" value={hidden.data?.total ?? "…"} hint="3+ fails, 2× the works" />
        </div>
      </Card>
      <Card title="All coupons" wide>
        <div className="adm-bar">
          <input value={text} onChange={(e) => { setText(e.target.value); setPage(0); }}
            placeholder="Search code, note, store, event, user" aria-label="Search coupons" />
          <select value={show} onChange={(e) => { setShow(e.target.value as Show); setPage(0); }} aria-label="Show">
            <option value="all">All</option>
            <option value="shown">Shown</option>
            <option value="hidden">Hidden by votes</option>
          </select>
        </div>
        {!list.data ? <Loader /> : list.data.items.length === 0 ? <p className="adm-note">No coupons.</p> : (
          <table className="adm-table adm-coupons">
            <thead>
              <tr><th>Code</th><th>Note</th><th>Store</th><th>Event</th><th>By</th><th>👍 / 👎</th><th>Added</th><th /></tr>
            </thead>
            <tbody>{list.data.items.map((c) => <Row key={keyQuery(c)} c={c} />)}</tbody>
          </table>
        )}
        {pages > 1 && (
          <div className="adm-bar">
            <button className="adm-btn ghost" disabled={page === 0} onClick={() => setPage(page - 1)}>‹ Prev</button>
            <span>{page + 1} / {pages}</span>
            <button className="adm-btn ghost" disabled={page + 1 >= pages} onClick={() => setPage(page + 1)}>Next ›</button>
          </div>
        )}
        {list.isError && <p className="adm-err">{String(list.error)}</p>}
      </Card>
    </div>
  );
}

function Row({ c }: { c: AdminCoupon }) {
  const qc = useQueryClient();
  const [editing, setEditing] = useState(false);
  const [code, setCode] = useState(c.code);
  const [note, setNote] = useState(c.note ?? "");
  const [error, setError] = useState("");
  const run = async (method: "PATCH" | "DELETE", body?: unknown) => {
    setError("");
    try {
      await call(`/admin/api/coupons?${keyQuery(c)}`, { method, body: body === undefined ? undefined : JSON.stringify(body) });
      setEditing(false);
      await qc.invalidateQueries({ queryKey: ["coupons"] });
    } catch (e) {
      setError(String(e instanceof Error ? e.message : e));
    }
  };
  const save = () => run("PATCH", { ...(code.trim() !== c.code ? { code: code.trim() } : {}), note: note.trim() });
  return (
    <tr className={c.hidden ? "adm-dim" : ""}>
      <td dir="ltr">
        {editing ? <input value={code} maxLength={16} onChange={(e) => setCode(e.target.value.replace(/\s/g, ""))} aria-label="Code" />
          : <code dir="ltr">{c.code}</code>}
        {c.hidden && <small className="adm-warn"> hidden</small>}
      </td>
      <td dir="auto">{editing ? <input value={note} maxLength={80} onChange={(e) => setNote(e.target.value)} aria-label="Note" /> : c.note ?? "—"}</td>
      <td>{sourceName(c.store)}</td>
      <td dir="auto"><Link to={eventPath({ id: c.event_id, slug: c.slug, code: c.event_code })} target="_blank">{c.title}</Link>
        <br /><small>{when(c.start_at)}</small></td>
      <td dir="auto">{c.user_name ?? <i>Guest</i>}{c.user_email && <><br /><small>{c.user_email}</small></>}</td>
      <td>{c.works} / {c.fails}</td>
      <td><small>{when(c.created_at)}</small></td>
      <td>
        <div className="adm-bar">
          {editing ? (
            <>
              <button className="adm-btn" onClick={save}>Save</button>
              <button className="adm-btn ghost" onClick={() => { setEditing(false); setCode(c.code); setNote(c.note ?? ""); }}>Cancel</button>
            </>
          ) : (
            <>
              <button className="adm-btn ghost" onClick={() => setEditing(true)}>Edit</button>
              <button className="adm-btn danger" onClick={() => { if (confirm(`Remove coupon ${c.code}?`)) void run("DELETE"); }}>Remove</button>
            </>
          )}
        </div>
        {error && <p className="adm-err">{error}</p>}
      </td>
    </tr>
  );
}
