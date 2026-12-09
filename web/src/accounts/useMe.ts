// The signed-in user (null when signed out) and our own writes to /api/me*.
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";

export interface Me {
  id: string;
  name: string;
  email: string;
  picture: string | null;
  locale: "he" | "en";
  role: string;
  digest_opt_in: boolean;
  gender: "male" | "female" | "none" | null;
}

/** A write from our pages: the header the server checks for (a cross-site form can't set it). */
export async function send<T = unknown>(url: string, method: string, body?: unknown): Promise<T | null> {
  const res = await fetch(url, {
    method,
    credentials: "same-origin",
    headers: { "X-Requested-With": "spotx", ...(body === undefined ? {} : { "Content-Type": "application/json" }) },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!res.ok) throw new Error(String(res.status));
  return res.status === 204 ? null : res.json();
}

export type Provider = "google" | "facebook";

const useSiteQuery = () => useQuery({ queryKey: ["site"], queryFn: () => fetch("/site").then((r) => r.json()) });

export function useSite() {
  return useSiteQuery().data;
}

/** Google or Facebook sign-in is configured on the server (GET /site): otherwise no account UI at all. */
export function useAccountsOn() {
  return useSite()?.accounts === true;
}

/** The "Continue with ..." buttons to show, in order. */
export function useProviders(): Provider[] {
  return useSite()?.providers ?? [];
}

export function useMe() {
  const on = useAccountsOn();
  return useQuery<Me | null>({
    queryKey: ["me"],
    queryFn: async () => {
      const res = await fetch("/api/me", { credentials: "same-origin" });
      if (res.status === 401) return null; // signed out
      // Anything else (a deploy's 503, a timeout) keeps the last answer: it signed the visitor out for 5 minutes.
      if (!res.ok) throw new Error(`${res.status} /api/me`);
      return res.json();
    },
    enabled: on,
    staleTime: 5 * 60_000,
  });
}

const SIGNED_HINT = "me:in";

/** Signed in? While /api/me is on its way, this browser's last answer: the header's first paint already has the
 *  signed-in layout (a phone hides the language button, the bell's place is kept), not one that flips a moment
 *  later. Only the layout guesses; who is signed in still comes from /api/me. */
export function useSignedInGuess(): boolean {
  const on = useAccountsOn();
  const me = useMe();
  const waiting = useMeWaiting();
  useEffect(() => {
    if (!me.isSuccess) return;
    try { localStorage.setItem(SIGNED_HINT, me.data ? "1" : "0"); } catch { /* blocked: no guess next time */ }
  }, [me.isSuccess, me.data]);
  if (waiting) {
    try { return localStorage.getItem(SIGNED_HINT) === "1"; } catch { return false; }
  }
  return on && !!me.data;
}

/** Who is signed in is not known yet: /site (accounts on?) or then /api/me is still on its way. /api/me waits for
 *  /site (enabled: on), and until then useMe is not "loading": the header showed the signed-out layout (no bell or
 *  account place, the guest's "Saved" pill) and then jumped. A failed /site or /api/me is an answer, not a wait. */
export function useMeWaiting(): boolean {
  const site = useSiteQuery();
  const me = useMe();
  return site.isPending || (site.data?.accounts === true && me.isPending);
}

/** Where "Continue with Google / Facebook" goes: back to this page afterwards. ``terms``: the visitor ticked
 *  "I agree to the Terms and the Privacy policy" (the server opens no new account without it). */
export const signInUrl = (next = location.pathname + location.search, provider: Provider = "google", terms = true) =>
  `/auth/${provider}/login?next=${encodeURIComponent(next)}${terms ? "&terms=true" : ""}`;

/** The account's saved ids kept in this browser for the hearts' first paint (saved/useSaved.ts). */
export const SAVED_KEPT = "saved:account-ids";

export function useSignOut() {
  const qc = useQueryClient();
  return async () => {
    await send("/api/auth/logout", "POST");
    try { localStorage.removeItem(SAVED_KEPT); } catch { /* blocked: nothing was kept */ }
    qc.setQueryData(["me"], null);
    await qc.invalidateQueries();
  };
}

/** A signed-in read of /api/me/...: an error status throws (react-query keeps the last data) instead of being
 *  stored as the data. A 401 after signing out in another tab was kept as the bell's data and opening the bell
 *  crashed the page on `items.length` (1.12.2026). */
export async function meJSON<T>(url: string): Promise<T> {
  const res = await fetch(url, { credentials: "same-origin" });
  if (!res.ok) throw new Error(`${res.status} ${url}`);
  return res.json();
}
