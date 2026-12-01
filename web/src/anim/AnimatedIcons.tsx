// Animated icons from useAnimations (react-useanimations, MIT). The Lottie data is bundled with the site: the browser
// loads nothing from outside. Under prefers-reduced-motion the library shows each icon still or at its end state.
// One place for the icons the site uses, so each spot gets the same look.
import { useEffect, useRef, useState } from "react";
import UseAnimations from "react-useanimations";
import bell from "react-useanimations/lib/notification4";
import check from "react-useanimations/lib/checkmark";
import heart from "react-useanimations/lib/heart";

/** The header bell: rings once each time ``count`` goes up after the first load, and on hover. */
export function RingingBell({ count, size = 18 }: { count: number; size?: number }) {
  const first = useRef<number | null>(null);
  const [rings, setRings] = useState(0);
  useEffect(() => {
    if (first.current === null) {
      first.current = count; // the first answer is not news: no ring on page load
      return;
    }
    if (count > first.current) setRings((n) => n + 1);
    first.current = count;
  }, [count]);
  // A new key remounts the icon with autoplay: it plays once. Before any news it waits for a hover.
  return (
    <UseAnimations key={rings} animation={bell} size={size} strokeColor="currentColor" interaction="hover-replay"
      autoplay={rings > 0} loop={false} aria-hidden className="anim-icon" />
  );
}

/** The save heart: fills when ``on`` turns true, empties when it turns false (the button owns the click). */
export function HeartIcon({ on, size = 18 }: { on: boolean; size?: number }) {
  return (
    <UseAnimations animation={heart} size={size} strokeColor="currentColor" fillColor="currentColor"
      interaction="click-toggle" active={on} aria-hidden className="anim-icon" />
  );
}

/** A small bell before an action's label: rings on hover. */
export function HoverBell({ size = 16 }: { size?: number }) {
  return <UseAnimations animation={bell} size={size} strokeColor="currentColor" interaction="hover-replay" loop={false} aria-hidden className="anim-icon" />;
}

/** A checkmark that draws itself once: an action just succeeded. */
export function DoneCheck({ size = 16 }: { size?: number }) {
  return <UseAnimations animation={check} size={size} strokeColor="currentColor" autoplay loop={false} aria-hidden className="anim-icon" />;
}

/** A label without its leading emoji, when the animated icon stands in for it ("🔔 שמירה כהתראה", "✓ נשמר"). */
export const withoutLead = (text: string, lead: string) => (text.startsWith(lead) ? text.slice(lead.length).trimStart() : text);
