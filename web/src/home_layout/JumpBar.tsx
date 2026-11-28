// The sticky bar of the home page's sections: one button per section on the page, the one in view marked
// (aria-current). Arrow keys move between the buttons, in the page's direction.
import { useEffect, useRef, type KeyboardEvent } from "react";
import { useSectionText } from "./i18n";

export interface JumpItem { key: string; icon?: string; title: string }

export function JumpBar({ items, active, onJump }: { items: JumpItem[]; active: string | null; onJump: (key: string) => void }) {
  const { s } = useSectionText();
  const bar = useRef<HTMLDivElement>(null);
  // The active button stays in the bar's view (the bar only: the page itself never scrolls for it).
  useEffect(() => {
    const box = bar.current;
    const btn = box?.querySelector<HTMLElement>('[aria-current="true"]');
    if (!box || !btn) return;
    const b = btn.getBoundingClientRect();
    const r = box.getBoundingClientRect();
    if (b.left < r.left) box.scrollBy({ left: b.left - r.left - 24 });
    else if (b.right > r.right) box.scrollBy({ left: b.right - r.right + 24 });
  }, [active]);
  if (items.length < 2) return null;
  const keys = (e: KeyboardEvent<HTMLDivElement>) => {
    const buttons = [...(bar.current?.querySelectorAll<HTMLButtonElement>("button") ?? [])];
    const i = buttons.indexOf(document.activeElement as HTMLButtonElement);
    if (i < 0) return;
    const rtl = getComputedStyle(e.currentTarget).direction === "rtl";
    const step = e.key === "ArrowRight" ? (rtl ? -1 : 1) : e.key === "ArrowLeft" ? (rtl ? 1 : -1) : 0;
    const to = e.key === "Home" ? 0 : e.key === "End" ? buttons.length - 1 : step ? Math.min(buttons.length - 1, Math.max(0, i + step)) : -1;
    if (to < 0) return;
    e.preventDefault();
    buttons[to].focus();
  };
  return (
    <nav className="home-jump" aria-label={s.jump}>
      <div className="home-jump-row" ref={bar} onKeyDown={keys}>
        {items.map((it) => (
          <button key={it.key} type="button" aria-current={it.key === active ? "true" : undefined} onClick={() => onJump(it.key)}>
            {it.icon && <span aria-hidden>{it.icon}</span>}{it.title}
          </button>
        ))}
      </div>
    </nav>
  );
}
