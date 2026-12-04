// Saved events, one hook for both states. Signed out: the ids live on this device (localStorage
// "spotx-saved"). Signed in: the server, toggled optimistically. On sign-in the device's list is merged
// into the account once, then cleared here.
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef } from "react";
import { create } from "zustand";
import { persist } from "zustand/middleware";
import { meJSON, SAVED_KEPT, send, useMe, useSignedInGuess } from "../accounts/useMe";
import { useWeb } from "../site_params/useWeb";
import type { EventSummary } from "../types";

interface LocalSaved {
  ids: string[];
  toggle: (id: string, max: number) => void; // max: site.web.saved_local_max
  clear: () => void;
}

export const useLocalSaved = create<LocalSaved>()(
  persist(
    (set) => ({
      ids: [],
      toggle: (id, max) => set((s) => ({ ids: s.ids.includes(id) ? s.ids.filter((x) => x !== id) : [id, ...s.ids].slice(0, max) })),
      clear: () => set({ ids: [] }),
    }),
    { name: "spotx-saved" },
  ),
);

export interface SavedList {
  ids: string[];
  items: EventSummary[];
}

// The signed-in list's ids as last fetched, kept in this browser: the hearts' first paint on the next visit, while
// /api/me and /api/me/saved are on their way (a saved heart was drawn empty and filled a moment later). Kept with
// the account's id: another account signing in on this browser never sees them; signing out removes them.
interface Kept { id: string; ids: string[] }
const kept: Kept | null = (() => {
  try {
    const k = JSON.parse(localStorage.getItem(SAVED_KEPT) ?? "null") as Kept | null;
    return k && typeof k.id === "string" && Array.isArray(k.ids) ? k : null; // an older plain list: not used
  } catch { return null; }
})();

/** The signed-in user's saved events (null while signed out). */
export function useServerSaved() {
  const me = useMe().data;
  return useQuery<SavedList>({
    queryKey: ["saved", me?.id],
    queryFn: async () => {
      const list = await meJSON<SavedList>("/api/me/saved");
      if (me) {
        try { localStorage.setItem(SAVED_KEPT, JSON.stringify({ id: me.id, ids: list.ids })); } catch { /* full or blocked: only a late heart */ }
      }
      return list;
    },
    enabled: !!me,
    staleTime: 60_000,
  });
}

/** Once signed in, the events saved on this device join the account. Mounted once (the header's SavedLink),
 *  not in useSaved: every save button on the page calls that, and each would send its own merge. */
export function useMergeOnSignIn() {
  const me = useMe().data;
  const qc = useQueryClient();
  const ids = useLocalSaved((s) => s.ids);
  const clear = useLocalSaved((s) => s.clear);
  const busy = useRef(false);
  useEffect(() => {
    if (!me || !ids.length || busy.current) return;
    busy.current = true;
    send<SavedList>("/api/me/saved/merge", "POST", { ids })
      .then((list) => { qc.setQueryData(["saved", me.id], list); clear(); })
      .catch(() => {}) // tried again on the next page
      .finally(() => { busy.current = false; });
    // On sign-in and when the local list grows: not on every new array of the same ids (it merged them).
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [me?.id, ids.length]);
}

export function useSaved() {
  const meQuery = useMe();
  const me = meQuery.data;
  const signedIn = useSignedInGuess();
  const qc = useQueryClient();
  const local = useLocalSaved();
  const maxLocal = useWeb().saved_local_max;
  const server = useServerSaved();
  // Signed in (or so last time, /api/me still coming) and the list not here yet: the ids kept from the last visit,
  // only this account's.
  const guessing = !me && meQuery.isLoading && signedIn;
  const keptIds = kept && (guessing || kept.id === me?.id) ? kept.ids : [];
  const ids = me ? server.data?.ids ?? keptIds : guessing ? keptIds : local.ids;

  const toggle = async (id: string) => {
    if (guessing) return; // who is signed in is not known yet: neither the account nor this device's list
    if (!me) return local.toggle(id, maxLocal);
    const key = ["saved", me.id];
    await qc.cancelQueries({ queryKey: key }); // a first fetch still on its way must not overwrite this click
    const before = qc.getQueryData<SavedList>(key);
    const shown = before?.ids ?? keptIds; // what the heart shows: the kept ids until the list arrives
    const on = shown.includes(id);
    qc.setQueryData<SavedList>(key, {
      ids: on ? shown.filter((x) => x !== id) : [id, ...shown],
      items: before?.items ?? [],
    });
    try {
      await send(`/api/me/saved/${encodeURIComponent(id)}`, on ? "DELETE" : "PUT");
    } catch {
      qc.setQueryData(key, before); // put the button back as it was
    }
    qc.invalidateQueries({ queryKey: key });
  };

  return { ids, count: ids.length, isSaved: (id: string) => ids.includes(id), toggle };
}
