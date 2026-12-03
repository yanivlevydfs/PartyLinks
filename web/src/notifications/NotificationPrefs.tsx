// "What to notify me about" under the push panel on /alerts: one switch per kind (reminders before saved events,
// price drops of saved events, friends' answers to my plans, a nudge a day before a plan I said "maybe" to). Shown once push is on in at least one browser.
import { usePush } from "../push/usePush";
import { useT } from "../ui";
import { KINDS, useNotificationPrefs, type Kind } from "./useNotificationPrefs";
import "./notifications.css";

const TEXT: Record<"he" | "en", { title: string; failed: string; kinds: Record<Kind, [string, string]> }> = {
  he: {
    title: "על מה להתריע",
    failed: "השינוי לא נשמר, נסו שוב",
    kinds: {
      reminders: ["⏰ תזכורת לפני אירוע ששמרתי", "יום לפני ושעתיים לפני"],
      prices: ["💸 ירידת מחיר באירוע ששמרתי", "כשהמחיר יורד ב-5% או יותר"],
      answers: ["👥 תשובות חברים לקבוצה שלי", "כשמישהו עונה ב\"מי בא איתי\""],
      maybes: ["🤔 תזכורת כשעניתי \"אולי\"", "יום לפני האירוע: באים או לא?"],
    },
  },
  en: {
    title: "What to notify me about",
    failed: "The change wasn't saved, try again",
    kinds: {
      reminders: ["⏰ Reminder before an event I saved", "A day before and two hours before"],
      prices: ["💸 Price drop on an event I saved", "When the price falls by 5% or more"],
      answers: ["👥 Friends' answers to my groups", "When someone answers \"who's coming?\""],
      maybes: ["🤔 A nudge when I said \"maybe\"", "A day before the event: coming or not?"],
    },
  },
};

export default function NotificationPrefs() {
  const { lang } = useT();
  const t = TEXT[lang === "en" ? "en" : "he"];
  const push = usePush();
  const { prefs, set, failed } = useNotificationPrefs();
  if (!push.available || push.devices === 0 || !prefs) return null;
  return (
    <section className="notif-prefs" aria-labelledby="notif-prefs-title">
      <h3 id="notif-prefs-title">{t.title}</h3>
      <ul>
        {KINDS.map((kind) => (
          <li key={kind}>
            <label className="alert-switch notif-pref">
              <input type="checkbox" role="switch" className="switch" checked={prefs[kind]} onChange={() => set(kind, !prefs[kind])} />
              <span>
                {t.kinds[kind][0]}
                <small>{t.kinds[kind][1]}</small>
              </span>
            </label>
          </li>
        ))}
      </ul>
      {failed && <p className="adm-err" role="alert">{t.failed}</p>}
    </section>
  );
}
