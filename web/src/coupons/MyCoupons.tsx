// The profile's "My coupons": every code I shared, with its event; edit or remove each. A past event's
// coupons are gone with it (the server deletes them with the event).
import { useState } from "react";
import { Link } from "react-router-dom";
import { eventPath, sourceName, TZ, useT } from "../ui";
import { CopyCode, EditForm, errorText } from "./EventCoupons";
import { useCouponText } from "./i18n";
import { useCouponActions, useMyCoupons, type MyCoupon } from "./useCoupons";
import "./coupons.css";

export function MyCoupons() {
  const t = useCouponText();
  const { data } = useMyCoupons(true);
  if (!data) return null; // coupons off
  return (
    <section className="acc-form coupons my-coupons" aria-labelledby="my-coupons-title">
      <h2 id="my-coupons-title">🏷️ {t.myTitle}{data.items.length > 0 && <span className="coupons-count">{data.items.length}</span>}</h2>
      {data.items.length === 0 ? <p className="muted">{t.myEmpty}</p> : (
        <ul className="coupon-list">
          {data.items.map((c) => <Mine key={`${c.store}|${c.event_id}|${c.code}`} c={c} />)}
        </ul>
      )}
    </section>
  );
}

function Mine({ c }: { c: MyCoupon }) {
  const t = useCouponText();
  const site = useT().t;
  const { remove } = useCouponActions();
  const [editing, setEditing] = useState(false);
  const [error, setError] = useState("");
  const date = c.start_at
    ? new Date(c.start_at).toLocaleDateString(site.locale, { timeZone: TZ, day: "numeric", month: "numeric" })
    : "";
  const doRemove = async () => {
    if (!confirm(t.removeAsk)) return;
    try { await remove(c); } catch (e) { setError(errorText(t, e)); }
  };
  return (
    <li className={"coupon" + (c.hidden ? " is-hidden" : "")}>
      <Link className="coupon-event" to={eventPath({ id: c.event_id, slug: c.slug, code: c.event_code })} dir="auto">
        {c.title}{date && <small> · {date}</small>}
      </Link>
      {editing ? <EditForm c={c} onDone={() => setEditing(false)} /> : (
        <>
          <div className="coupon-main">
            <b className="coupon-store">{sourceName(c.store)}</b>
            <CopyCode code={c.code} />
            {c.note && <span className="coupon-text" dir="auto">{c.note}</span>}
          </div>
          {c.hidden && <p className="coupon-hidden">{t.hidden}</p>}
          <div className="coupon-bar">
            <span className="muted">{t.workedN(c.works)} · {t.failedN(c.fails)}</span>
            <span className="coupon-own">
              <button type="button" className="link-btn" onClick={() => setEditing(true)}>{t.edit}</button>
              <button type="button" className="link-btn danger" onClick={doRemove}>{t.remove}</button>
            </span>
          </div>
        </>
      )}
      {error && <p className="coupon-error" role="alert">{error}</p>}
    </li>
  );
}
