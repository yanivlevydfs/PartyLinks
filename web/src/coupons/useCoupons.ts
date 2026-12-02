// Coupons: an event's list (every store of its group), adding, voting, the user's own list and removal.
// Every write carries our header (X-Requested-With), as /api/me's do; a refused write throws CouponError
// with the server's reason ("duplicate", "code_invalid"...), which the form shows in its own words.
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useMe } from "../accounts/useMe";

export interface Coupon {
  store: string;
  event_id: string;
  code: string;
  note: string | null;
  works: number;
  fails: number;
  last_worked_at: string | null;
  created_at: string;
  mine: boolean;
  my_vote: boolean | null;
  hidden: boolean;
}

export interface CouponStore {
  store: string;
  event_id: string;
  resale: boolean;
}

export interface EventCouponList {
  stores: CouponStore[];
  items: Coupon[];
  admin: boolean;
}

export interface MyCoupon extends Coupon {
  title: string;
  slug: string | null;
  event_code: string | null;
  start_at: string | null;
}

export interface AdminCoupon extends MyCoupon {
  user_name: string;
  user_email: string;
}

export class CouponError extends Error {}

async function call<T>(url: string, method = "GET", body?: unknown): Promise<T> {
  const res = await fetch(url, {
    method,
    credentials: "same-origin",
    headers: { "X-Requested-With": "spotx", ...(body === undefined ? {} : { "Content-Type": "application/json" }) },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!res.ok) {
    const detail = await res.json().then((j: { detail?: unknown }) => j.detail, () => undefined);
    throw new CouponError(typeof detail === "string" ? detail : "other");
  }
  return (res.status === 204 ? null : await res.json()) as T;
}

// One coupon's key in the query string, never the path: a code may hold "/", "#" or "%".
const keyQuery = (c: Pick<Coupon, "store" | "event_id" | "code">) =>
  new URLSearchParams({ store: c.store, event_id: c.event_id, code: c.code }).toString();

/** An event's coupons (null when the feature is off or the event is gone: the section then hides). */
export function useEventCoupons(eventId: string) {
  const me = useMe().data;
  return useQuery<EventCouponList | null>({
    queryKey: ["coupons", eventId, me?.id ?? null],
    queryFn: () => call<EventCouponList>(`/api/coupons/${encodeURIComponent(eventId)}`).catch(() => null),
    staleTime: 60_000,
  });
}

export function useMyCoupons(enabled: boolean) {
  return useQuery<{ items: MyCoupon[] } | null>({
    queryKey: ["coupons", "mine"],
    queryFn: () => call<{ items: MyCoupon[] }>("/api/me/coupons").catch(() => null),
    enabled,
    staleTime: 30_000,
  });
}

export function useCouponActions() {
  const qc = useQueryClient();
  const refresh = () => qc.invalidateQueries({ queryKey: ["coupons"] });
  return {
    add: async (body: { store: string; event_id: string; code: string; note: string }) => {
      const added = await call<Coupon>("/api/coupons", "POST", body);
      await refresh();
      return added;
    },
    vote: async (c: Coupon, worked: boolean | null) => {
      await call<Coupon>("/api/coupons/vote", "POST", { store: c.store, event_id: c.event_id, code: c.code, worked });
      await refresh();
    },
    /** Code and / or note; a new code starts its votes over. ``admin``: any coupon (the admin's route). */
    edit: async (c: Coupon, change: { code?: string; note?: string }, admin = false) => {
      const edited = await call<Coupon>(`${admin ? "/admin/api/coupons" : "/api/me/coupons"}?${keyQuery(c)}`, "PATCH", change);
      await refresh();
      return edited;
    },
    remove: async (c: Coupon, admin = false) => {
      await call<null>(`${admin ? "/admin/api/coupons" : "/api/me/coupons"}?${keyQuery(c)}`, "DELETE");
      await refresh();
    },
  };
}
