// The header bell (signed in only): new matches of the user's alerts. Opening it marks them seen.
// Back from Google with ?save_alert=..., it also saves the alert the visitor asked for before signing in.
// On phones the bell button hides and the avatar menu's BellMenuItem opens the same panel.
import { useEffect, useRef, useState } from "react";
import { create } from "zustand";
import { Link } from "react-router-dom";
import { meJSON, send, useMe, useSignedInGuess } from "../accounts/useMe";
import { RingingBell } from "../anim/AnimatedIcons";
import { eventPath, Img, Loader, sized, TZ, useT, when } from "../ui";
import { useAlertText } from "./i18n";
import { pendingCriteria, SAVE_PARAM, takePending } from "./SaveAlertButton";
import { isEmpty, useAlertActions, useAlerts, useBell, useCriteriaName, type BellHeld } from "./useAlerts";
import "./alerts.css";

/** Whether the bell's panel is open: shared, so the avatar menu's row can open it. */
const usePanel = create<{ open: boolean; setOpen: (open: boolean) => void }>((set) => ({ open: false, setOpen: (open) => set({ open }) }));

/** Opens or closes the panel; opening marks the news seen. */
function useToggle() {
  const { open, setOpen } = usePanel();
  const bell = useBell();
  return () => {
    setOpen(!open);
    if (!open && bell.data?.unseen) send("/api/me/bell/seen", "POST").then(() => bell.refetch()).catch(() => {});
  };
}

/** The avatar menu's "Alerts" row with the unseen count (phones, where the header has no bell button). */
export function BellMenuItem({ onClick }: { onClick: () => void }) {
  const t = useAlertText();
  const unseen = useBell().data?.unseen ?? 0;
  const toggle = useToggle();
  return (
    <button role="menuitem" className="menu-phone menu-count" onClick={() => { onClick(); toggle(); }}>
      <span>🔔 {t.bell}</span>
      {unseen > 0 && <b aria-hidden>{unseen > 99 ? "99+" : unseen}</b>}
    </button>
  );
}

/** Back from Google with ?save_alert=...: save the alert the visitor asked for, and say whether it worked.
 *  Only when this tab just sent them to Google for it (takePending): a stale or replayed URL just loses the param. */
type Saved = { ok: true; id: number | null; name: string } | { ok: false } | null; // id null: no Undo
function usePendingAlert(setSaved: (s: Saved) => void) {
  const me = useMe().data;
  const { create } = useAlertActions();
  const name = useCriteriaName();
  useEffect(() => {
    const url = new URL(location.href);
    const pending = url.searchParams.get(SAVE_PARAM);
    if (!me || !pending) return;
    url.searchParams.delete(SAVE_PARAM);
    history.replaceState(history.state, "", url.pathname + url.search + url.hash);
    if (!takePending(pending)) return;
    const criteria = pendingCriteria(pending);
    if (criteria && !isEmpty(criteria)) {
      const n = name(criteria);
      // The same search saved twice comes back as the old alert: no Undo then (it would delete that one).
      meJSON<{ items: { id: number }[] }>("/api/me/alerts").then(async (list) => {
        const a = (await create(criteria, n))!;
        setSaved({ ok: true, id: list.items.some((x) => x.id === a.id) ? null : a.id, name: n });
      }).catch(() => setSaved({ ok: false }));
    }
    // Once per sign-in (me.id): the alert saved while signed out is created once, not on every render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [me?.id]);
}

/** Matches over the day's alert cap wait for room: how many, and from when they come (Israel time). */
function BellHeldNote({ held }: { held: BellHeld }) {
  const t = useAlertText();
  const { lang } = useT();
  const when = held.until
    ? new Date(held.until).toLocaleString(lang === "he" ? "he-IL" : "en-GB",
      { timeZone: TZ, weekday: "short", hour: "2-digit", minute: "2-digit" })
    : null;
  return <p className="bell-held" role="note">⏳ {t.bellHeld(held.count, held.per_day, when)}</p>;
}

// Empty bell: "no alerts yet" only when there are none; with alerts saved, nothing new has matched yet.
// Its own component, so the alerts list is fetched only when the open bell is empty.
function BellEmpty() {
  const t = useAlertText();
  const alerts = useAlerts().data?.items;
  if (!alerts) return null;
  return <p className="muted">{alerts.length ? t.bellWaiting(alerts.length) : t.bellEmpty}</p>;
}

export function Bell() {
  const t = useAlertText();
  const { t: ui } = useT();
  const me = useMe().data;
  const signedIn = useSignedInGuess();
  const bell = useBell();
  const { clear, remove: removeAlert } = useAlertActions();
  const { open, setOpen } = usePanel();
  const toggle = useToggle();
  const box = useRef<HTMLDivElement>(null);
  const [saved, setSaved] = useState<Saved>(null);
  usePendingAlert(setSaved);
  useEffect(() => {
    if (saved === null) return;
    const done = setTimeout(() => setSaved(null), 12000);
    return () => clearTimeout(done);
  }, [saved]);
  useEffect(() => {
    if (!open) return;
    const away = (e: Event) => { if (!box.current?.contains(e.target as Node)) setOpen(false); };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("pointerdown", away);
    document.addEventListener("keydown", esc);
    return () => { document.removeEventListener("pointerdown", away); document.removeEventListener("keydown", esc); };
  }, [open, setOpen]); // setOpen: the panel store's, stable
  // Signed in last time and /api/me still coming: the loader holds the bell's place (no late jump of the header).
  if (!me) return signedIn ? <div className="bell"><span className="bell-btn bell-wait" aria-busy="true"><Loader small /></span></div> : null;
  const unseen = bell.data?.unseen ?? 0;
  /** Remove one notification, or all of them (no id). */
  const remove = (eventId?: string) => { clear(eventId).catch(() => {}); };
  return (
    <div className="bell" ref={box}>
      <button className="bell-btn" aria-haspopup="true" aria-expanded={open} onClick={toggle}
        aria-label={unseen ? `${t.bell}: ${t.unseen(unseen)}` : t.bell}>
        <RingingBell count={unseen} />
        {unseen > 0 && <b aria-hidden>{unseen > 99 ? "99+" : unseen}</b>}
      </button>
      <span className="sr-only" aria-live="polite">{unseen ? t.unseen(unseen) : ""}</span>
      {saved && (
        <p className="bell-toast" role="status">
          {saved.ok ? <><span dir="auto">{t.saved}: {saved.name}</span>{" "}
            {saved.id !== null && <button type="button" className="link-btn" onClick={() => { removeAlert(saved.id!).catch(() => {}); setSaved(null); }}>{t.undo}</button>}</>
            : t.failed}
        </p>
      )}
      {open && (
        <div className="bell-pop">
          <div className="bell-head">
            <b className="bell-title">{t.bell}</b>
            <span className="bell-links">
              <Link to="/alerts" onClick={() => setOpen(false)}>{t.bellAll}</Link>
              {!!bell.data?.items.length && <button type="button" className="link-btn" onClick={() => remove()}>{t.clearAll}</button>}
            </span>
          </div>
          {!!bell.data?.held?.count && <BellHeldNote held={bell.data.held} />}
          {!bell.data?.items.length ? (
            <BellEmpty />
          ) : (
            <ul>
              {bell.data.items.map((h) => (
                <li key={h.event.id} className={h.seen ? "" : "new"}>
                  <Link to={eventPath(h.event)} onClick={() => setOpen(false)}>
                    {/* No picture: a small placeholder, not the cards' title-as-artwork (unreadable at this size). */}
                    {h.event.cover_url ?? h.event.image_url
                      ? <Img src={sized(h.event.cover_url ?? h.event.image_url, 640)} alt="" className="bell-img" />
                      : <span className="bell-img bell-noimg" aria-hidden>🎉</span>}
                    <span>
                      <b dir="auto">{h.event.title}</b>
                      <small>{when(h.event, ui, { weekday: "short", day: "numeric", month: "numeric", hour: "2-digit", minute: "2-digit" })}</small>
                    </span>
                  </Link>
                  <Link className="bell-why" to="/alerts" onClick={() => setOpen(false)} title={t.why} dir="auto">🔔 {h.alert}</Link>
                  <button type="button" className="bell-x" aria-label={`${t.remove}: ${h.event.title}`} title={t.remove}
                    onClick={() => remove(h.event.id)}>✕</button>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}
