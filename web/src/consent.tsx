// Cookie / local-storage consent, per the Israeli Privacy Protection Law, 1981 (as amended by
// Amendment 13, in force 14.8.2025): tell visitors what is stored on their device and which third
// parties receive their data, and load optional third-party content only after an informed, freely
// given, opt-in choice that is as easy to refuse or withdraw as to give.
//
// The site sets no advertising cookies. Strictly necessary storage needs no consent but is disclosed;
// the optional categories are usage statistics (Google Analytics, not even loaded until allowed) and
// external content (OpenFreeMap map tiles).
// STORAGE below is also the table on the privacy page (/privacy): keep it in sync with the code.
import { useEffect, useId, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { create } from "zustand";
import { TZ, useT } from "./ui";

export type Category = "analytics" | "external";
const OPTIONAL: Category[] = ["analytics", "external"];

const GA_ID = "G-40YENQPX7X";

/** Loads Google Analytics on consent; on withdrawal stops it and deletes its cookies. */
function analytics(on: boolean) {
  const w = window as unknown as Record<string, unknown> & { dataLayer?: unknown[]; gtag?: (...a: unknown[]) => void };
  w[`ga-disable-${GA_ID}`] = !on; // gtag's own off switch: no more hits from this page
  if (!on) {
    for (const c of document.cookie.split("; ")) {
      const name = c.split("=")[0];
      if (!name.startsWith("_ga")) continue;
      // GA sets them on the widest domain it can; clear every level of the hostname.
      const parts = location.hostname.split(".");
      for (let i = 0; i < parts.length; i++) {
        document.cookie = `${name}=; Max-Age=0; path=/; domain=.${parts.slice(i).join(".")}`;
      }
      document.cookie = `${name}=; Max-Age=0; path=/`;
    }
    return;
  }
  if (w.gtag) return;
  w.dataLayer = w.dataLayer || [];
  // gtag needs the arguments object itself, not an array
  w.gtag = function () { w.dataLayer!.push(arguments); }; // eslint-disable-line prefer-rest-params
  w.gtag("js", new Date());
  w.gtag("config", GA_ID); // page views on client-side navigation come from GA's history tracking
  const s = document.createElement("script");
  s.async = true;
  s.src = `https://www.googletagmanager.com/gtag/js?id=${GA_ID}`;
  document.head.append(s);
}

// Bump when a category is added or the use of data changes: everyone is asked again.
export const CONSENT_VERSION = 2;
// The choice is kept on the device (strictly necessary: it records the consent itself) so the banner
// doesn't come back on every refresh or page; asked again after this long, or on a new version.
const CONSENT_KEY = "partylinks-consent";
const CONSENT_MAX_DAYS = 30;

type Choices = Record<Category, boolean>;
export interface Consent {
  v: number;
  id: string; // random, identifies this record if the visitor asks about their consent
  at: string; // ISO time of the choice
  choices: Choices;
}

interface ConsentState {
  consent: Consent | null;
  panel: "banner" | "settings" | null;
  save: (choices: Choices) => void;
  openSettings: () => void;
  close: () => void;
}

/** The saved choice, if it is this version's and not older than CONSENT_MAX_DAYS. */
function stored(): Consent | null {
  try {
    const c = JSON.parse(localStorage.getItem(CONSENT_KEY) ?? "null") as Consent | null;
    if (c?.v === CONSENT_VERSION && Date.now() - Date.parse(c.at) < CONSENT_MAX_DAYS * 864e5) return c;
    localStorage.removeItem(CONSENT_KEY);
  } catch {}
  return null;
}
const saved = stored();
if (saved) analytics(saved.choices.analytics);

export const useConsent = create<ConsentState>()((set, get) => ({
  consent: saved,
  panel: saved ? null : "banner",
  save: (choices) => {
    const consent: Consent = { v: CONSENT_VERSION, id: get().consent?.id ?? crypto.randomUUID(), at: new Date().toISOString(), choices };
    set({ consent, panel: null });
    try { localStorage.setItem(CONSENT_KEY, JSON.stringify(consent)); } catch {}
    analytics(choices.analytics);
  },
  openSettings: () => set({ panel: "settings" }),
  // Closing without a choice is only possible once one was made; until then the banner stays.
  close: () => set((s) => ({ panel: s.consent ? null : "banner" })),
}));

/** Whether the visitor agreed to a category (false until they choose). */
export const useAllowed = (c: Category) => useConsent((s) => !!s.consent?.choices[c]);

const all = (value: boolean) => Object.fromEntries(OPTIONAL.map((c) => [c, value])) as Choices;

// --------------------------------------------------------------------------- what we store / send
type Text = { he: string; en: string };
export interface StorageItem {
  name: string;
  provider: Text;
  kind: Text;
  purpose: Text;
  duration: Text;
  category: "necessary" | Category;
}

const US = { he: "האתר (צד ראשון)", en: "This site (first party)" };
const LOCAL = { he: "אחסון מקומי (localStorage)", en: "Local storage (localStorage)" };
const REQUEST = { he: "בקשת רשת לצד שלישי", en: "Request to a third party" };
const NONE = { he: "לא נשמר במכשיר", en: "Nothing stored on the device" };

export const STORAGE: StorageItem[] = [
  {
    name: CONSENT_KEY, provider: US, kind: LOCAL, category: "necessary",
    purpose: { he: "הבחירה שלך בחלון העוגיות (מה אישרת ומתי), כדי שלא נשאל שוב בכל עמוד.", en: "Your choice in the cookie window (what you allowed and when), so we don't ask again on every page." },
    duration: { he: "30 יום, או עד שינוי במדיניות שמחייב הסכמה חדשה", en: "30 days, or until a policy change that needs new consent" },
  },
  {
    name: "partylinks", provider: US, kind: LOCAL, category: "necessary",
    purpose: { he: "שמירת שפת התצוגה שבחרת (עברית / אנגלית).", en: "Remembers the display language you chose (Hebrew / English)." },
    duration: { he: "עד שתמחקו את נתוני האתר בדפדפן", en: "Until you clear the site's data in your browser" },
  },
  {
    name: "asw-user-settings", provider: US, category: "necessary",
    kind: { he: "אחסון מקומי (או עוגייה, אם האחסון חסום)", en: "Local storage (or a cookie if storage is blocked)" },
    purpose: { he: "שמירת הגדרות תפריט הנגישות שבחרת (גודל טקסט, ניגודיות וכו').", en: "Remembers your accessibility-menu settings (text size, contrast, etc.)." },
    duration: { he: "עד שתמחקו את נתוני האתר בדפדפן", en: "Until you clear the site's data in your browser" },
  },
  {
    name: "partylinks-install-dismissed", provider: US, kind: LOCAL, category: "necessary",
    purpose: { he: "זמן הסגירה של באנר ההתקנה למסך הבית, כדי שלא יוצג שוב במשך 14 יום.", en: "When you closed the add-to-home-screen banner, so it stays hidden for 14 days." },
    duration: { he: "14 יום", en: "14 days" },
  },
  {
    name: "partylinks-admin-token", provider: US, category: "necessary",
    kind: { he: "אחסון לסשן (sessionStorage)", en: "Session storage (sessionStorage)" },
    purpose: { he: "כניסה לממשק הניהול בלבד; לא נוצר אצל גולשים רגילים.", en: "Admin console sign-in only; never set for regular visitors." },
    duration: { he: "עד סגירת הלשונית", en: "Until the tab is closed" },
  },
  {
    name: "spotx-saved", provider: US, kind: LOCAL, category: "necessary",
    purpose: { he: "האירועים ששמרתם בלב, כשאינכם מחוברים לחשבון. נשמר רק במכשיר: עמוד השמורים שולח את מזהי האירועים כדי להציג אותם, ואיננו שומרים אותם. בכניסה לחשבון הרשימה עוברת אליו ונמחקת מהמכשיר.", en: "The events you saved with the heart while not signed in. Kept on this device only: the saved page sends the event ids to show them, and we don't store them. When you sign in, the list moves to your account and is cleared here." },
    duration: { he: "עד שתמחקו את נתוני האתר בדפדפן", en: "Until you clear the site's data in your browser" },
  },
  {
    name: "spotx_session", provider: US, category: "necessary",
    kind: { he: "עוגייה (HttpOnly, מאובטחת)", en: "Cookie (HttpOnly, secure)" },
    purpose: { he: "השארת המחובר לחשבון (רק למי שהתחבר, עם Google, Facebook או מפתח גישה). אצלנו נשמרת רק טביעת SHA-256 שלה; יציאה מוחקת אותה.", en: "Keeps you signed in (only if you signed in, with Google, Facebook or a passkey). We keep only its SHA-256 fingerprint; signing out deletes it." },
    duration: { he: "30 יום מהשימוש האחרון", en: "30 days from last use" },
  },
  {
    name: "spotx_signin", provider: US, category: "necessary",
    kind: { he: "עוגייה חתומה", en: "Signed cookie" },
    purpose: { he: "אבטחת תהליך הכניסה עם Google או Facebook (מניעת זיוף בקשה); נוצרת רק כשלוחצים על כפתור הכניסה.", en: "Secures signing in with Google or Facebook (stops forged requests); set only when you press a sign-in button." },
    duration: { he: "10 דקות", en: "10 minutes" },
  },
  {
    name: "q:rails2, q:sponsored, q:events-kept", provider: US, kind: LOCAL, category: "necessary",
    purpose: { he: "עותק של שורות דף הבית, האירועים הממומנים ועמודי האירועים בחו\"ל שכבר נטענו (נתוני אירועים ציבוריים בלבד, בלי שום דבר עליכם), כדי שהדף ייפתח מהר בביקור הבא.", en: "A copy of the home page rows, the sponsored events and the abroad event pages already loaded (public event data only, nothing about you), so the page opens fast next time." },
    duration: { he: "עד שתמחקו את נתוני האתר בדפדפן", en: "Until you clear the site's data in your browser" },
  },
  {
    name: "facetView", provider: US, kind: LOCAL, category: "necessary",
    purpose: { he: "התצוגה שבחרתם בעמודי המקומות והאמנים (רשת או רשימה).", en: "The view you chose on the venues and artists pages (grid or list)." },
    duration: { he: "עד שתמחקו את נתוני האתר בדפדפן", en: "Until you clear the site's data in your browser" },
  },
  {
    name: "partylinks-telegram-fab-closed", provider: US, kind: LOCAL, category: "necessary",
    purpose: { he: "מתי סגרתם את כפתור הבוט בטלגרם, כדי שלא יוצג שוב לזמן מה.", en: "When you closed the Telegram bot button, so it stays hidden for a while." },
    duration: { he: "עד שתמחקו את נתוני האתר בדפדפן", en: "Until you clear the site's data in your browser" },
  },
  {
    name: "spotx-passkey-here, spotx-passkey-snooze", provider: US, kind: LOCAL, category: "necessary",
    purpose: { he: "האם למכשיר הזה יש מפתח גישה לחשבון, ומתי דחיתם את ההצעה ליצור אחד (לא נשאל שוב 30 יום).", en: "Whether this device has a passkey for your account, and when you declined the offer to make one (not asked again for 30 days)." },
    duration: { he: "עד שתמחקו את נתוני האתר בדפדפן", en: "Until you clear the site's data in your browser" },
  },
  {
    name: "plan-voter, plan-name", provider: US, kind: LOCAL, category: "necessary",
    purpose: { he: "בסקר \"מי בא איתי?\": מזהה אקראי של המכשיר הזה והשם שכתבתם, כדי שתוכלו לשנות את התשובה שלכם.", en: "In a \"who's coming?\" poll: a random id for this device and the name you typed, so you can change your answer." },
    duration: { he: "עד שתמחקו את נתוני האתר בדפדפן", en: "Until you clear the site's data in your browser" },
  },
  {
    name: "push-subscription", provider: US, category: "necessary",
    kind: { he: "מנוי התראות בדפדפן (Push API)", en: "Browser push subscription (Push API)" },
    purpose: { he: "רק אם הפעלתם התראות לטלפון ולמחשב: כתובת המנוי של הדפדפן הזה בשירות ההתראות שלו (Google, Mozilla או Apple) ומפתחות ההצפנה שלו, כדי לשלוח לכאן התראות על אירועים חדשים שמתאימים להתראות שלכם. נמחק כשאתם מכבים.", en: "Only if you turned on phone and computer notifications: this browser's subscription address at its push service (Google, Mozilla or Apple) and its encryption keys, to send notifications of new events matching your alerts here. Deleted when you turn them off." },
    duration: { he: "עד שתכבו את ההתראות", en: "Until you turn notifications off" },
  },
  {
    name: "pl-save-alert, partylinks-tg-app, chunk-reload", provider: US, category: "necessary",
    kind: { he: "אחסון לסשן (sessionStorage)", en: "Session storage (sessionStorage)" },
    purpose: { he: "התראה ששמרתם לפני הכניסה לחשבון (נוצרת אחריה), סימון שהאתר נפתח מתוך הבוט בטלגרם, והגנה מטעינה חוזרת בלולאה אחרי עדכון של האתר.", en: "An alert you saved before signing in (created after it), a mark that the site was opened from the Telegram bot, and a guard against a reload loop after a site update." },
    duration: { he: "עד סגירת הלשונית", en: "Until the tab is closed" },
  },
  {
    name: "w.soundcloud.com, open.spotify.com, www.youtube-nocookie.com", provider: { he: "SoundCloud, Spotify, YouTube", en: "SoundCloud, Spotify, YouTube" }, kind: REQUEST, category: "external",
    purpose: { he: "נגן של אמן בעמוד האמן, רק אחרי לחיצה על כפתור ההשמעה. השירות מקבל את כתובת ה-IP ופרטי הדפדפן, ו-SoundCloud ו-Spotify עשויים לשמור עוגיות משלהם.", en: "An artist's player on the artist page, only after you press play. The service receives your IP address and browser details; SoundCloud and Spotify may set their own cookies." },
    duration: { he: "לפי מדיניות השירות", en: "As set by the service" },
  },
  {
    name: "cdn.jsdelivr.net", provider: { he: "jsDelivr (רשת הפצת תוכן)", en: "jsDelivr (content delivery network)" }, kind: REQUEST, category: "necessary",
    purpose: { he: "טעינת קובצי השפה וגופן הדיסלקציה של תפריט הנגישות. השרת מקבל את כתובת ה-IP ופרטי הדפדפן.", en: "Loads the accessibility menu's language files and dyslexia font. The server receives your IP address and browser details." },
    duration: NONE,
  },
  {
    name: "_ga, _ga_40YENQPX7X", provider: { he: "Google (ארה\"ב)", en: "Google (USA)" }, category: "analytics",
    kind: { he: "עוגייה", en: "Cookie" },
    purpose: { he: "Google Analytics: מזהה אקראי שמבחין בין מבקרים, כדי לספור ביקורים ועמודים שנצפו.", en: "Google Analytics: a random ID that tells visitors apart, to count visits and pages viewed." },
    duration: { he: "שנתיים", en: "2 years" },
  },
  {
    name: "googletagmanager.com, google-analytics.com", provider: { he: "Google (ארה\"ב)", en: "Google (USA)" }, kind: REQUEST, category: "analytics",
    purpose: { he: "טעינת Google Analytics ושליחת נתוני הגלישה: העמודים שנצפו, פרטי הדפדפן והמכשיר, ומיקום משוער לפי כתובת ה-IP.", en: "Loads Google Analytics and sends usage data: pages viewed, browser and device details, and an approximate location from your IP address." },
    duration: NONE,
  },
  {
    name: "tiles.openfreemap.org", provider: { he: "OpenFreeMap", en: "OpenFreeMap" }, kind: REQUEST, category: "external",
    purpose: { he: "אריחי המפה בעמוד המפה. השרת מקבל את כתובת ה-IP, פרטי הדפדפן ואזור המפה שמוצג.", en: "Map tiles on the map page. The server receives your IP address, browser details and the map area shown." },
    duration: NONE,
  },
];

// --------------------------------------------------------------------------- UI
const TEXT = {
  he: {
    region: "הסכמה לעוגיות ולתוכן חיצוני",
    title: "הפרטיות שלך חשובה לנו",
    body: "אנחנו שומרים בדפדפן רק את מה שנחוץ להפעלת האתר: למשל השפה, הגדרות הנגישות ועותק של האירועים לטעינה מהירה (הפירוט המלא בהגדרות). הבחירה שלך נשמרת בדפדפן ל-30 יום, כדי שלא נשאל שוב בכל עמוד. אין באתר עוגיות פרסום. בהסכמתך נטענים גם Google Analytics, לסטטיסטיקת גלישה, ומפת OpenFreeMap; שניהם מקבלים את כתובת ה-IP שלך. אפשר לשנות את הבחירה בכל עת דרך \"הגדרות עוגיות\" בתחתית העמוד.",
    policy: "מדיניות הפרטיות והעוגיות",
    acceptAll: "אישור הכל",
    rejectAll: "דחיית הכל",
    customize: "התאמה אישית",
    save: "שמירת הבחירה",
    settingsTitle: "הגדרות עוגיות ותוכן חיצוני",
    always: "תמיד פעיל",
    details: "מה נשמר ולמי נשלח",
    lastChoice: (d: string) => `הבחירה האחרונה נשמרה ב-${d}.`,
    close: "סגירה",
    categories: {
      necessary: { title: "הכרחי", text: "נדרש כדי שהאתר יעבוד ויזכור את השפה והגדרות הנגישות. אינו משמש למעקב ולא ניתן לכבות אותו." },
      analytics: { title: "סטטיסטיקה (Google Analytics)", text: "ספירת ביקורים ועמודים שנצפו, כדי לדעת מה מעניין ולשפר את האתר. Google מקבלת את נתוני הגלישה ושומרת עוגייה עם מזהה אקראי." },
      external: { title: "תוכן חיצוני (מפה)", text: "טעינת אריחי המפה מ-OpenFreeMap בעמוד המפה. בלי הסכמה, המפה לא תיטען עד שתאשרו זאת שם." },
    },
    col: { name: "שם", provider: "ספק", purpose: "מטרה", duration: "משך" },
  },
  en: {
    region: "Cookie and external content consent",
    title: "Your privacy matters to us",
    body: "We only store what the site needs to work in your browser: for example your language, your accessibility settings and a copy of the events for fast loading (full list in the settings). Your choice is kept in your browser for 30 days, so we don't ask again on every page. There are no advertising cookies. With your consent we also load Google Analytics, for usage statistics, and the OpenFreeMap map; both receive your IP address. You can change your choice at any time from \"Cookie settings\" at the bottom of the page.",
    policy: "Privacy and cookie policy",
    acceptAll: "Accept all",
    rejectAll: "Reject all",
    customize: "Customize",
    save: "Save my choice",
    settingsTitle: "Cookie and external content settings",
    always: "Always on",
    details: "What is stored and who receives it",
    lastChoice: (d: string) => `Your last choice was saved on ${d}.`,
    close: "Close",
    categories: {
      necessary: { title: "Strictly necessary", text: "Needed for the site to work and remember your language and accessibility settings. Never used for tracking; can't be switched off." },
      analytics: { title: "Statistics (Google Analytics)", text: "Counts visits and pages viewed, so we know what interests people and can improve the site. Google receives the usage data and sets a cookie with a random ID." },
      external: { title: "External content (map)", text: "Loads map tiles from OpenFreeMap on the map page. Without consent, the map won't load until you allow it there." },
    },
    col: { name: "Name", provider: "Provider", purpose: "Purpose", duration: "Duration" },
  },
};

export function CookieConsent() {
  const { t: ui, lang } = useT();
  const t = TEXT[lang];
  const { consent, panel, save, close } = useConsent();
  const [choices, setChoices] = useState<Choices>(consent?.choices ?? all(false));
  const [custom, setCustom] = useState(false);
  const ref = useRef<HTMLElement>(null);
  const titleId = useId();
  const settings = panel === "settings" || custom;

  // Opened from the footer: move focus in, and back to the opener when it closes.
  useEffect(() => {
    if (panel !== "settings") return;
    const opener = document.activeElement as HTMLElement | null;
    setChoices(consent?.choices ?? all(false));
    ref.current?.focus();
    return () => opener?.focus?.();
  }, [panel]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!panel) return null;
  const choose = (c: Choices) => { setCustom(false); save(c); };
  const onKey = (e: React.KeyboardEvent) => {
    if (e.key !== "Escape") return;
    if (custom && !consent) setCustom(false);
    else close();
  };

  return (
    <section
      ref={ref}
      className={"consent" + (settings ? " open" : "")}
      role="dialog"
      aria-modal="false"
      aria-labelledby={titleId}
      tabIndex={-1}
      onKeyDown={onKey}
    >
      <div className="consent-in">
        <h2 id={titleId}>{settings ? t.settingsTitle : t.title}</h2>
        {!settings && (
          <p>
            {t.body} <Link to="/privacy">{t.policy}</Link>
          </p>
        )}

        {settings && (
          <>
            <ul className="consent-cats">
              <Cat title={t.categories.necessary.title} text={t.categories.necessary.text} on disabled label={t.always} />
              {OPTIONAL.map((c) => (
                <Cat
                  key={c}
                  title={t.categories[c].title}
                  text={t.categories[c].text}
                  on={choices[c]}
                  onChange={(on) => setChoices({ ...choices, [c]: on })}
                />
              ))}
            </ul>
            <details className="consent-details">
              <summary>{t.details}</summary>
              <StorageTable />
            </details>
            <p className="consent-meta">
              <Link to="/privacy">{t.policy}</Link>
              {consent && <> · {t.lastChoice(new Date(consent.at).toLocaleString(ui.locale, { timeZone: TZ, dateStyle: "medium", timeStyle: "short" }))}</>}
            </p>
          </>
        )}

        {/* Accept and reject get the same weight: refusing must be as easy as agreeing. */}
        <div className="consent-btns">
          <button className="c-btn" onClick={() => choose(all(true))}>{t.acceptAll}</button>
          <button className="c-btn" onClick={() => choose(all(false))}>{t.rejectAll}</button>
          {settings ? (
            <button className="c-btn ghost" onClick={() => choose(choices)}>{t.save}</button>
          ) : (
            <button className="c-btn ghost" onClick={() => setCustom(true)}>{t.customize}</button>
          )}
          {panel === "settings" && consent && (
            <button className="c-btn ghost" onClick={close}>{t.close}</button>
          )}
        </div>
      </div>
    </section>
  );
}

function Cat({ title, text, on, disabled, label, onChange }: {
  title: string; text: string; on: boolean; disabled?: boolean; label?: string; onChange?: (on: boolean) => void;
}) {
  const id = useId();
  return (
    <li className="consent-cat">
      <div>
        <label htmlFor={id}><b>{title}</b></label>
        <p id={id + "-d"}>{text}</p>
      </div>
      <span className="switch-wrap">
        {label && <small>{label}</small>}
        <input
          id={id}
          type="checkbox"
          role="switch"
          className="switch"
          checked={on}
          disabled={disabled}
          aria-describedby={id + "-d"}
          onChange={(e) => onChange?.(e.target.checked)}
        />
      </span>
    </li>
  );
}

/** What the site stores on the device and which third parties it contacts (banner details, /privacy). */
export function StorageTable() {
  const { lang } = useT();
  const t = TEXT[lang];
  return (
    <div className="table-scroll">
      <table className="storage">
        <thead>
          <tr><th>{t.col.name}</th><th>{t.col.provider}</th><th>{t.col.purpose}</th><th>{t.col.duration}</th></tr>
        </thead>
        <tbody>
          {STORAGE.map((s) => (
            <tr key={s.name}>
              <td><code dir="ltr">{s.name}</code><small>{s.kind[lang]} · {t.categories[s.category].title}</small></td>
              <td>{s.provider[lang]}</td>
              <td>{s.purpose[lang]}</td>
              <td>{s.duration[lang]}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
