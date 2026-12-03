// The user's switch for each push notification kind (src/partylinks/notifications): GET / PATCH /api/me/notifications.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { meJSON, send, useMe } from "../accounts/useMe";

export const KINDS = ["reminders", "prices", "answers", "maybes"] as const;
export type Kind = (typeof KINDS)[number];
export type Prefs = Record<Kind, boolean>;

export function useNotificationPrefs() {
  const me = useMe().data;
  const qc = useQueryClient();
  const key = ["notification-prefs", me?.id];
  const prefs = useQuery<Prefs>({ queryKey: key, queryFn: () => meJSON("/api/me/notifications"), enabled: !!me });
  const toggle = useMutation({
    mutationFn: (change: Partial<Prefs>) => send<Prefs>("/api/me/notifications", "PATCH", change),
    // The switch moves at once; the server's answer (or the old value, on an error) settles it.
    onMutate: (change) => {
      const before = qc.getQueryData<Prefs>(key);
      if (before) qc.setQueryData(key, { ...before, ...change });
      return before;
    },
    onError: (_e, _change, before) => before && qc.setQueryData(key, before),
    onSuccess: (saved) => saved && qc.setQueryData(key, saved),
  });
  return { prefs: prefs.data, set: (kind: Kind, on: boolean) => toggle.mutate({ [kind]: on }), failed: toggle.isError };
}
