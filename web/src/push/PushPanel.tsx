// "Notifications on this phone / computer" on /alerts: turn push on here (the browser asks only after this tap),
// off here, or off on every device; how to get it on an iPhone; what to do when the browser blocked the site.
import { useState } from "react";
import { useT } from "../ui";
import { usePush } from "./usePush";
import "./push.css";

const TEXT = {
  he: {
    title: "התראות לטלפון ולמחשב",
    intro: "כשעולה אירוע חדש שמתאים להתראות שלך, תקבלו התראה קופצת גם כשהאתר סגור.",
    on: "פועלות במכשיר הזה",
    enable: "🔔 הפעלת התראות במכשיר הזה",
    disable: "כיבוי במכשיר הזה",
    disableAll: "כיבוי בכל המכשירים",
    devices: (n: number) => (n === 1 ? "פועלות במכשיר אחד" : `פועלות ב־${n} מכשירים`),
    perAlert: "אפשר גם לכבות התראה אחת בלבד, במתג \"התראה לטלפון\" שלה.",
    denied: "הדפדפן חוסם התראות מהאתר. כדי להפעיל: לחצו על סמל המנעול ליד כתובת האתר, ואפשרו התראות.",
    install: "באייפון ובאייפד התראות עובדות רק מהאתר שבמסך הבית: לחצו על כפתור השיתוף ⬆️ ב-Safari, בחרו \"הוספה למסך הבית\", ופתחו את SPOTX משם.",
    unsupported: "הדפדפן הזה לא תומך בהתראות. אפשר להפעיל אותן מ-Chrome, Edge, Firefox או Safari.",
    refused: "לא אישרתם התראות בדפדפן, אז הן לא הופעלו.",
    failed: "משהו השתבש, נסו שוב",
    offer: "📱 לקבל גם התראה לטלפון",
  },
  en: {
    title: "Notifications on your phone and computer",
    intro: "When a new event matches your alerts, you get a notification, even when the site is closed.",
    on: "On for this device",
    enable: "🔔 Turn on for this device",
    disable: "Turn off here",
    disableAll: "Turn off on all devices",
    devices: (n: number) => (n === 1 ? "On for one device" : `On for ${n} devices`),
    perAlert: "You can also turn off a single alert with its \"Phone notification\" switch.",
    denied: "Your browser blocks notifications from this site. To allow them: tap the lock next to the address and allow notifications.",
    install: "On iPhone and iPad, notifications only work from the home screen: tap Share ⬆️ in Safari, choose \"Add to Home Screen\", and open SPOTX from there.",
    unsupported: "This browser doesn't support notifications. Try Chrome, Edge, Firefox or Safari.",
    refused: "You didn't allow notifications in the browser, so they're off.",
    failed: "Something went wrong, try again",
    offer: "📱 Also notify my phone",
  },
};

export function usePushText() {
  const { lang } = useT();
  return TEXT[lang === "en" ? "en" : "he"];
}

export default function PushPanel() {
  const t = usePushText();
  const push = usePush();
  const [note, setNote] = useState("");
  if (!push.available && push.state !== "install" && push.state !== "unsupported") return null; // off on the server
  const run = async (fn: () => Promise<unknown>) => {
    setNote("");
    try {
      if ((await fn()) === false) setNote(t.refused);
    } catch {
      setNote(t.failed);
    }
  };
  return (
    <section className="push-panel" aria-labelledby="push-title">
      <h2 id="push-title">{t.title}</h2>
      <p className="push-intro">{t.intro}</p>
      {push.state === "install" && <p className="push-note">{t.install}</p>}
      {push.state === "unsupported" && <p className="push-note">{t.unsupported}</p>}
      {push.state === "denied" && <p className="push-note">{t.denied}</p>}
      {push.state === "off" && (
        <button type="button" className="c-btn" disabled={push.busy} onClick={() => run(push.enable)}>{t.enable}</button>
      )}
      {push.state === "on" && (
        <div className="push-row">
          <span className="push-on">✓ {t.on}</span>
          <button type="button" className="c-btn ghost" disabled={push.busy} onClick={() => run(push.disable)}>{t.disable}</button>
        </div>
      )}
      {push.devices > 0 && (
        <div className="push-row">
          <small className="push-devices">{t.devices(push.devices)}</small>
          {push.devices > 1 || push.state !== "on" ? (
            <button type="button" className="c-btn ghost" disabled={push.busy} onClick={() => run(push.disableAll)}>{t.disableAll}</button>
          ) : null}
        </div>
      )}
      {push.devices > 0 && <p className="push-hint">{t.perAlert}</p>}
      {note && <p className="adm-err" role="alert">{note}</p>}
    </section>
  );
}
