// Web push on this browser (src/partylinks/push): its state, turning it on (asks the browser's permission: only
// ever after a tap), off here, or off on every device. GET/POST/DELETE /api/me/push.
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { meJSON, send, useMe } from "../accounts/useMe";

interface PushStatus {
  enabled: boolean;
  public_key: string;
  devices: number;
}

/** unsupported: no push in this browser; install: an iPhone / iPad tab (push only once added to the home screen);
 * denied: the user blocked notifications for the site in the browser; off / on: this browser. */
export type PushState = "loading" | "unsupported" | "install" | "denied" | "off" | "on";

const supported = () =>
  typeof window !== "undefined" && "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;

const isIOS = () => typeof navigator !== "undefined" && /iPhone|iPad|iPod/.test(navigator.userAgent);
const standalone = () =>
  typeof window !== "undefined" &&
  (window.matchMedia?.("(display-mode: standalone)").matches || (navigator as { standalone?: boolean }).standalone === true);

/** The VAPID key as the bytes PushManager.subscribe takes. */
function keyBytes(base64url: string): Uint8Array {
  const pad = "=".repeat((4 - (base64url.length % 4)) % 4);
  const raw = atob((base64url + pad).replace(/-/g, "+").replace(/_/g, "/"));
  return Uint8Array.from(raw, (c) => c.charCodeAt(0));
}

async function registration(): Promise<ServiceWorkerRegistration> {
  // main.tsx registers /sw.js in production; here too, so a page opened before it finished (or a dev build) works.
  return (await navigator.serviceWorker.getRegistration()) ?? navigator.serviceWorker.register("/sw.js");
}

async function current(): Promise<PushSubscription | null> {
  if (!supported()) return null;
  const reg = await navigator.serviceWorker.getRegistration();
  return reg ? reg.pushManager.getSubscription() : null;
}

export function usePush() {
  const me = useMe().data;
  const qc = useQueryClient();
  const [busy, setBusy] = useState(false);
  const status = useQuery<PushStatus>({
    queryKey: ["push", me?.id],
    queryFn: () => meJSON("/api/me/push"),
    enabled: !!me,
  });
  // This browser's own subscription (the server's count covers every device of the user).
  const here = useQuery<string | null>({
    queryKey: ["push-here", me?.id],
    queryFn: async () => (await current())?.endpoint ?? null,
    enabled: !!me && supported(),
  });

  let state: PushState = "loading";
  if (!supported()) state = isIOS() && !standalone() ? "install" : "unsupported";
  else if (status.data && here.isFetched) {
    if (Notification.permission === "denied") state = "denied";
    else state = here.data ? "on" : "off";
  }

  const refresh = () => Promise.all([qc.invalidateQueries({ queryKey: ["push"] }), qc.invalidateQueries({ queryKey: ["push-here"] })]);

  return {
    state,
    available: !!status.data?.enabled,
    devices: status.data?.devices ?? 0,
    busy,
    /** Ask the browser, subscribe, tell the server, then send a test notification so the user sees it works. */
    enable: async (): Promise<boolean> => {
      if (!status.data?.public_key) return false;
      setBusy(true);
      try {
        if ((await Notification.requestPermission()) !== "granted") return false;
        const reg = await registration();
        await navigator.serviceWorker.ready;
        const sub =
          (await reg.pushManager.getSubscription()) ??
          (await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: keyBytes(status.data.public_key) }));
        const json = sub.toJSON();
        await send("/api/me/push", "POST", { endpoint: json.endpoint, keys: json.keys });
        await send("/api/me/push/test", "POST", { endpoint: json.endpoint }).catch(() => null);
        return true;
      } finally {
        setBusy(false);
        await refresh();
      }
    },
    /** Push off on this browser. */
    disable: async () => {
      setBusy(true);
      try {
        const sub = await current();
        if (sub) {
          await send("/api/me/push", "DELETE", { endpoint: sub.endpoint }).catch(() => null);
          await sub.unsubscribe();
        }
      } finally {
        setBusy(false);
        await refresh();
      }
    },
    /** Push off on every device of the user (this one is unsubscribed in the browser too). */
    disableAll: async () => {
      setBusy(true);
      try {
        await send("/api/me/push/all", "DELETE");
        await (await current())?.unsubscribe();
      } finally {
        setBusy(false);
        await refresh();
      }
    },
  };
}
