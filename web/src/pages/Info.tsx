// About, FAQ, contact and partnerships. Crawlers without JavaScript get the same texts from seo.py (INFO_PAGES, infoText.json).
// The contact address comes from config (site.email, else site.privacy.email) via GET /site.
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { ContactForm } from "../contact/ContactForm";
import type { Lang } from "../i18n";
import { Hero, HiddenEmail, Loader, useT, useTitle } from "../ui";
import infoText from "./infoText.json";

// Footer links, in this order.
export const INFO_LINKS: { path: string; label: Record<Lang, string> }[] = [
  { path: "/about", label: { he: "אודות", en: "About" } },
  { path: "/faq", label: { he: "שאלות נפוצות", en: "FAQ" } },
  { path: "/contact", label: { he: "צור קשר", en: "Contact us" } },
  { path: "/submit", label: { he: "הוספת אירוע", en: "Add an event" } },
  { path: "/partners", label: { he: "פרסום ושיתופי פעולה", en: "Advertise with us" } },
  { path: "/stores", label: { he: "חנויות הכרטיסים", en: "Ticket stores" } },
];

const title = (path: string, lang: Lang) => INFO_LINKS.find((l) => l.path === path)!.label[lang];

function useEmail() {
  return useQuery({ queryKey: ["site"], queryFn: () => fetch("/site").then((r) => r.json() as Promise<{ email?: string }>) });
}

export function Mail({ subject }: { subject?: string }) {
  const { lang } = useT();
  const site = useEmail();
  const email = site.data?.email;
  // Still coming: the loader, never "will be published soon" that turns into the address (the owner, 4.12.2026).
  if (site.isPending) return <p><Loader small /></p>;
  if (!email) return <p className="muted">{lang === "he" ? "כתובת הדוא\"ל תפורסם בקרוב." : "Our email address will be published soon."}</p>;
  return (
    <ul className="contact">
      <li>{lang === "he" ? "דוא\"ל" : "Email"}: <HiddenEmail code={email} subject={subject} /></li>
    </ul>
  );
}

function Back() {
  const { lang } = useT();
  return <p><Link to="/">{lang === "he" ? "לכל האירועים" : "All events"}</Link></p>;
}

const ABOUT = infoText.about; // infoText.json: the server's HTML of these pages reads it too (seo.py)

export function AboutPage() {
  const { lang } = useT();
  const t = ABOUT[lang];
  useTitle(title("/about", lang));
  return (
    <>
      <Hero title={title("/about", lang)} />
      <main className="wrap statement">
        <p>{t.intro}</p>
        <h2>{t.whyTitle}</h2>
        <p>{t.why}</p>
        <h2>{t.howTitle}</h2>
        <ul>{t.how.map((x) => <li key={x}>{x}</li>)}</ul>
        <h2>{t.freeTitle}</h2>
        <p>{t.free}</p>
        <h2>{title("/contact", lang)}</h2>
        <Mail />
        <p>
          <Link to="/faq">{title("/faq", lang)}</Link>{" · "}
          <Link to="/contact">{title("/contact", lang)}</Link>{" · "}
          <Link to="/partners">{title("/partners", lang)}</Link>
        </p>
      </main>
    </>
  );
}

const FAQ = infoText.faq as unknown as Record<Lang, [string, string][]>;

export function FaqPage() {
  const { lang } = useT();
  useTitle(title("/faq", lang));
  return (
    <>
      <Hero title={title("/faq", lang)} />
      <main className="wrap statement">
        {FAQ[lang].map(([q, a]) => (
          <section key={q}>
            <h2>{q}</h2>
            <p>{a}</p>
          </section>
        ))}
        <p><Link to="/contact">{lang === "he" ? "לא מצאתם תשובה? צרו קשר" : "Didn't find an answer? Contact us"}</Link></p>
      </main>
    </>
  );
}

const CONTACT = {
  he: {
    intro: "יש שאלה, הצעה, טעות באירוע או אירוע שחסר? נשמח לשמוע. כדי שנוכל לעזור מהר, צרפו קישור לאירוע או לעמוד הרלוונטי.",
    more: "מפיקים, מקומות ואתרי כרטיסים:",
    partners: "לעמוד הפרסום ושיתופי הפעולה",
    privacy: "בקשות בנושא פרטיות ונגישות:",
  },
  en: {
    intro: "A question, a suggestion, a wrong detail or a missing event? We'd love to hear from you. To help us answer quickly, include a link to the event or page.",
    more: "Promoters, venues and ticketing sites:",
    partners: "see Advertise with us",
    privacy: "Privacy and accessibility requests:",
  },
};

export function ContactPage() {
  const { lang } = useT();
  const t = CONTACT[lang];
  useTitle(title("/contact", lang));
  return (
    <>
      <Hero title={title("/contact", lang)} />
      <main className="wrap statement">
        <p>{t.intro}</p>
        <ContactForm />
        <Mail />
        <p>{t.more} <Link to="/partners">{t.partners}</Link></p>
        <p className="muted">
          {t.privacy} <Link to="/privacy">{lang === "he" ? "מדיניות פרטיות" : "Privacy policy"}</Link>
          {" · "}<Link to="/accessibility">{lang === "he" ? "הצהרת נגישות" : "Accessibility statement"}</Link>
        </p>
        <Back />
      </main>
    </>
  );
}
