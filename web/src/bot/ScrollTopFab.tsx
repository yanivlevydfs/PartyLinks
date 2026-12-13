// A round "back to the top" button, bottom-right above the Telegram button (TelegramFab.tsx), on every page.
// It appears once the page is scrolled more than about one screen down, and scrolls smoothly to the top
// (instantly under prefers-reduced-motion).
import { useEffect, useState } from "react";
import { useLocation } from "react-router-dom";
import { useT } from "../ui";
import "./scroll-top-fab.css";

const TEXT = { he: "חזרה לראש הדף", en: "Back to top" };

export function ScrollTopFab() {
  const { lang } = useT();
  const { pathname } = useLocation();
  const [shown, setShown] = useState(false);

  useEffect(() => {
    const check = () => setShown(window.scrollY > Math.max(600, window.innerHeight));
    check();
    window.addEventListener("scroll", check, { passive: true });
    return () => window.removeEventListener("scroll", check);
  }, []);

  if (pathname.startsWith("/admin") || pathname.endsWith("/map")) return null;
  const up = () => {
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    window.scrollTo({ top: 0, behavior: reduce ? "auto" : "smooth" });
  };

  return (
    <button
      type="button"
      className={`top-fab${shown ? " on" : ""}`}
      onClick={up}
      aria-label={TEXT[lang]}
      title={TEXT[lang]}
      tabIndex={shown ? 0 : -1}
      aria-hidden={!shown}
    >
      <svg viewBox="0 0 24 24" aria-hidden="true">
        <path d="M12 19V5M5.5 11.5 12 5l6.5 6.5" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" />
      </svg>
    </button>
  );
}
