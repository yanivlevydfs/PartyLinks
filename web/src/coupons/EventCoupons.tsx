// The event page's "Community coupons": every store's codes for this event (its whole group), best first.
// Copy a code in one tap, say whether it worked, share your own (signed in), edit or remove your own.
// The admin (signed in) edits or removes any. A code that keeps failing hides itself (partylinks.coupons.rules).
import { useState } from "react";
import { SignInSheet } from "../accounts/SignInSheet";
import { useAccountsOn, useMe } from "../accounts/useMe";
import { Loader, sourceName } from "../ui";
import { useCouponText, type CouponText } from "./i18n";
import { CouponError, useCouponActions, useEventCoupons, type Coupon, type CouponStore } from "./useCoupons";
import "./coupons.css";

const CODE_MAX = 16;
const NOTE_MAX = 80;

export const errorText = (t: CouponText, e: unknown) => t.errors[e instanceof CouponError ? e.message : "other"] ?? t.errors.other;

export function EventCoupons({ eventId }: { eventId: string }) {
  const t = useCouponText();
  const accounts = useAccountsOn();
  const me = useMe();
  const { data, isPending } = useEventCoupons(eventId);
  const [adding, setAdding] = useState(false);
  const [ask, setAsk] = useState(false);
  // Until the codes answer, the loader holds the section's place: it does not pop in above the page's body.
  if (isPending) return <section className="coupons coupons-wait" aria-busy="true"><Loader small /></section>;
  if (!data) return null; // coupons off, or the event is gone
  const signedIn = !!me.data;
  const needSignIn = () => { if (!signedIn && accounts) { setAsk(true); return true; } return !signedIn; };
  const stores = data.stores.filter((s) => !s.resale).concat(data.stores.filter((s) => s.resale));
  const many = new Set(data.items.map((c) => c.store)).size > 1 || stores.length > 1;
  return (
    <section className="coupons" aria-labelledby="coupons-title">
      <div className="coupons-head">
        <h4 id="coupons-title">🏷️ {t.title}{data.items.length > 0 && <span className="coupons-count">{data.items.length}</span>}</h4>
        {stores.length > 0 && !adding && (
          <button type="button" className="coupons-add" onClick={() => setAdding(true)}>{t.add}</button>
        )}
      </div>
      {data.items.length === 0 && !adding && <p className="muted">{stores.length ? t.empty : t.intro}</p>}
      {adding && <AddForm stores={stores} guest={!signedIn} onDone={() => setAdding(false)} />}
      {data.items.length > 0 && (
        <ul className="coupon-list">
          {data.items.map((c) => (
            <CouponItem key={`${c.store}|${c.event_id}|${c.code}`} c={c} showStore={many} admin={data.admin} onNeedSignIn={needSignIn} />
          ))}
        </ul>
      )}
      <p className="coupons-note">{t.disclaimer}</p>
      {ask && <SignInSheet title={t.signInTitle} text={t.signInText} next={location.pathname} onClose={() => setAsk(false)} />}
    </section>
  );
}

/** Anyone adds, signed in or not (the owner, 2.12.2026); a guest is told only the admin can change it then. */
function AddForm({ stores, guest, onDone }: { stores: CouponStore[]; guest: boolean; onDone: () => void }) {
  const t = useCouponText();
  const { add } = useCouponActions();
  const [store, setStore] = useState(`${stores[0].store}|${stores[0].event_id}`);
  const [code, setCode] = useState("");
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const submit = async (ev: React.FormEvent) => {
    ev.preventDefault();
    const [s, id] = [store.slice(0, store.indexOf("|")), store.slice(store.indexOf("|") + 1)];
    setBusy(true);
    setError("");
    try {
      await add({ store: s, event_id: id, code: code.trim(), note: note.trim() });
      onDone();
    } catch (e) {
      setError(errorText(t, e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <form className="coupon-form" onSubmit={submit}>
      {stores.length > 1 && (
        <label>{t.store}
          <select value={store} onChange={(e) => setStore(e.target.value)}>
            {stores.map((s) => (
              <option key={s.event_id} value={`${s.store}|${s.event_id}`}>{sourceName(s.store)}{s.resale ? ` · ${t.resale}` : ""}</option>
            ))}
          </select>
        </label>
      )}
      {stores.length === 1 && <p className="muted">{t.store}: <b>{sourceName(stores[0].store)}</b></p>}
      <label>{t.code}
        <input value={code} onChange={(e) => setCode(e.target.value.replace(/\s/g, ""))} maxLength={CODE_MAX} minLength={2}
          required dir="ltr" autoComplete="off" spellCheck={false} className="coupon-code-input" autoFocus />
        <small className="muted">{t.codeHint}</small>
      </label>
      <label>{t.note}
        <input value={note} onChange={(e) => setNote(e.target.value)} maxLength={NOTE_MAX} placeholder={t.notePlaceholder} dir="auto" />
      </label>
      {guest && <p className="muted coupon-guest">{t.guestNote}</p>}
      {error && <p className="coupon-error" role="alert">{error}</p>}
      <div className="coupon-form-bar">
        <button className="c-btn coupon-send" disabled={busy || code.trim().length < 2}>{t.send}</button>
        <button type="button" className="link-btn" onClick={onDone}>{t.cancel}</button>
      </div>
    </form>
  );
}

/** Edit a coupon's code and note in place (one's own, or any for the admin). */
export function EditForm({ c, admin = false, onDone }: { c: Coupon; admin?: boolean; onDone: () => void }) {
  const t = useCouponText();
  const { edit } = useCouponActions();
  const [code, setCode] = useState(c.code);
  const [note, setNote] = useState(c.note ?? "");
  const [error, setError] = useState("");
  const submit = async (ev: React.FormEvent) => {
    ev.preventDefault();
    setError("");
    try {
      await edit(c, { ...(code.trim() !== c.code ? { code: code.trim() } : {}), note: note.trim() }, admin);
      onDone();
    } catch (e) {
      setError(errorText(t, e));
    }
  };
  return (
    <form className="coupon-form inline" onSubmit={submit}>
      <input value={code} onChange={(e) => setCode(e.target.value.replace(/\s/g, ""))} maxLength={CODE_MAX} minLength={2} required
        dir="ltr" aria-label={t.code} className="coupon-code-input" autoFocus />
      <input value={note} onChange={(e) => setNote(e.target.value)} maxLength={NOTE_MAX} placeholder={t.notePlaceholder} dir="auto" aria-label={t.note} />
      {error && <p className="coupon-error" role="alert">{error}</p>}
      <div className="coupon-form-bar">
        <button className="c-btn coupon-send">{t.save}</button>
        <button type="button" className="link-btn" onClick={onDone}>{t.cancel}</button>
      </div>
    </form>
  );
}

export function CopyCode({ code }: { code: string }) {
  const t = useCouponText();
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    } catch { /* no clipboard (an old browser, http): the code is on screen to type */ }
  };
  return (
    <button type="button" className={"coupon-code" + (copied ? " copied" : "")} onClick={copy} title={t.copy} dir="ltr">
      <code>{code}</code>
      <span className="coupon-copy">{copied ? t.copied : t.copy}</span>
    </button>
  );
}

function CouponItem({ c, showStore, admin, onNeedSignIn }: { c: Coupon; showStore: boolean; admin: boolean; onNeedSignIn: () => boolean }) {
  const t = useCouponText();
  const { vote, remove } = useCouponActions();
  const [editing, setEditing] = useState(false);
  const [error, setError] = useState("");
  const canEdit = c.mine || admin;
  const doVote = async (worked: boolean) => {
    if (onNeedSignIn()) return;
    setError("");
    try { await vote(c, c.my_vote === worked ? null : worked); } catch (e) { setError(errorText(t, e)); }
  };
  const doRemove = async () => {
    if (!confirm(t.removeAsk)) return;
    try { await remove(c, admin && !c.mine); } catch (e) { setError(errorText(t, e)); }
  };
  if (editing) return <li className="coupon"><EditForm c={c} admin={admin && !c.mine} onDone={() => setEditing(false)} /></li>;
  return (
    <li className={"coupon" + (c.hidden ? " is-hidden" : "")}>
      <div className="coupon-main">
        {showStore && <b className="coupon-store">{sourceName(c.store)}</b>}
        <CopyCode code={c.code} />
        {c.note && <span className="coupon-text" dir="auto">{c.note}</span>}
        {c.mine && <span className="tag coupon-mine">{t.mine}</span>}
      </div>
      {c.hidden && <p className="coupon-hidden">{t.hidden}</p>}
      <div className="coupon-bar">
        {!c.mine ? (
          <>
            <button type="button" className={"coupon-vote yes" + (c.my_vote === true ? " on" : "")} aria-pressed={c.my_vote === true} onClick={() => doVote(true)}>
              👍 {t.worked}{c.works > 0 && <small> · {c.works}</small>}
            </button>
            <button type="button" className={"coupon-vote no" + (c.my_vote === false ? " on" : "")} aria-pressed={c.my_vote === false} onClick={() => doVote(false)}>
              👎 {t.failed}{c.fails > 0 && <small> · {c.fails}</small>}
            </button>
          </>
        ) : (
          <span className="muted">{t.workedN(c.works)} · {t.failedN(c.fails)}</span>
        )}
        {canEdit && (
          <span className="coupon-own">
            <button type="button" className="link-btn" onClick={() => setEditing(true)}>{t.edit}</button>
            <button type="button" className="link-btn danger" onClick={doRemove}>{t.remove}</button>
          </span>
        )}
      </div>
      {error && <p className="coupon-error" role="alert">{error}</p>}
    </li>
  );
}
