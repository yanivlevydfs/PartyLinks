// "We're going to X!": the banner everyone sees at the top of the plan once its creator decided, and the creator's
// form to decide (which party, a meeting time and place) or take it back. PUT / DELETE /plans/{id}/decision.
import { useState } from "react";
import { Link } from "react-router-dom";
import { eventPath, useT, when } from "../ui";
import { usePlanText } from "./i18n";
import { WRITE_HEADERS, type Plan } from "./types";

const wa = (text: string) => `https://api.whatsapp.com/send?text=${encodeURIComponent(text)}`;
const LONG = { weekday: "long", day: "numeric", month: "long", hour: "2-digit", minute: "2-digit" } as const;

async function write(plan: Plan, method: "PUT" | "DELETE", body?: unknown): Promise<Plan | null> {
  const res = await fetch(`/plans/${encodeURIComponent(plan.id)}/decision`, {
    method, headers: WRITE_HEADERS, body: body === undefined ? undefined : JSON.stringify(body),
  });
  return res.ok ? ((await res.json()) as Plan) : null;
}

/** The decision at the top of the page, for everyone; the creator can take it back. */
export function DecisionBanner({ plan, onSaved }: { plan: Plan; onSaved: (plan: Plan) => void }) {
  const { t } = useT();
  const p = usePlanText();
  const d = plan.decision;
  const e = d && plan.options.find((o) => o.id === d.event_id);
  if (!d || !e) return null;
  const whenText = when(e, t, LONG);
  const meet = [d.meet_time, d.meet_place].filter(Boolean).join(" · ");
  const url = `${window.location.origin}/plan/${plan.id}`;
  return (
    <section className="plan-decided" role="status">
      <h2 dir="auto">{p.decided(e.title)}</h2>
      <p>📅 <Link to={eventPath(e)}>{whenText}{e.venue_name ? ` · ${e.venue_name}` : ""}</Link></p>
      {meet && <p dir="auto">📍 {p.meet}: {meet}</p>}
      <div className="plan-more">
        <a className="plan-wa" href={wa(`${p.decisionMessage(e.title, whenText, meet)}\n${url}`)} target="_blank" rel="noopener noreferrer">{p.shareDecision}</a>
        {plan.owner && (
          <button type="button" className="f-pill" onClick={async () => { const next = await write(plan, "DELETE"); if (next) onSaved(next); }}>
            {p.undecide}
          </button>
        )}
      </div>
    </section>
  );
}

/** The creator's "decided?" form; nothing for anyone else, nor once decided (the banner shows it). */
export function DecideForm({ plan, onSaved }: { plan: Plan; onSaved: (plan: Plan) => void }) {
  const p = usePlanText();
  const [eventId, setEventId] = useState(plan.event.id);
  const [time, setTime] = useState("");
  const [place, setPlace] = useState("");
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  if (!plan.owner || plan.decision) return null;
  const decide = async () => {
    setBusy(true);
    const next = await write(plan, "PUT", { event_id: eventId, meet_time: time || null, meet_place: place.trim() || null });
    setBusy(false);
    setFailed(!next);
    if (next) onSaved(next);
  };
  return (
    <section className="plan-decide" aria-labelledby="plan-decide-h">
      <h2 id="plan-decide-h">{p.decideTitle}</h2>
      <p>{p.decideIntro}</p>
      <div className="plan-decide-fields">
        {plan.options.length > 1 && (
          <label>
            {p.decideWhere}
            <select value={eventId} onChange={(ev) => setEventId(ev.target.value)}>
              {plan.options.map((o) => <option key={o.id} value={o.id}>{o.title}</option>)}
            </select>
          </label>
        )}
        <label>
          {p.meetTime}
          <input type="time" value={time} onChange={(ev) => setTime(ev.target.value)} />
        </label>
        <label>
          {p.meetPlace}
          <input value={place} maxLength={80} onChange={(ev) => setPlace(ev.target.value)} placeholder={p.meetPlaceholder} />
        </label>
      </div>
      <button type="button" className="plan-wa" disabled={busy} onClick={decide}>{p.decide}</button>
      {failed && <p className="plan-note" role="alert">{p.failedSave}</p>}
    </section>
  );
}
