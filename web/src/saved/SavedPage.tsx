// /saved: the saved events, soonest first. Signed in from the account; signed out from this device.
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { SignInButton } from "../accounts/AccountSlot";
import { useNoIndex } from "../accounts/AccountPage";
import { useAccountsOn, useMe } from "../accounts/useMe";
import type { EventSummary } from "../types";
import { Card, Hero, Loader, useTitle } from "../ui";
import { useSavedText } from "./i18n";
import { useLocalSaved, useServerSaved } from "./useSaved";

function useDeviceCards(ids: string[]) {
  return useQuery<{ items: EventSummary[] }>({
    queryKey: ["saved-cards", ids],
    // Every saved id, 100 a request (the server's most cards a call): only the first 100 were asked for, so a
    // device with more saved (up to saved_local_max, 500) never showed the older ones (1.12.2026).
    queryFn: async () => {
      const items: EventSummary[] = [];
      for (let i = 0; i < ids.length; i += 100) {
        const res = await fetch(`/events/cards?${ids.slice(i, i + 100).map((x) => `ids=${encodeURIComponent(x)}`).join("&")}`);
        if (!res.ok) throw new Error(`${res.status} /events/cards`);
        items.push(...((await res.json()) as { items: EventSummary[] }).items);
      }
      items.sort((a, b) => (a.start_at ?? "").localeCompare(b.start_at ?? "")); // soonest first, as each answer is
      return { items };
    },
    enabled: ids.length > 0,
  });
}

export default function SavedPage() {
  const t = useSavedText();
  useTitle(t.title);
  useNoIndex();
  const on = useAccountsOn();
  const me = useMe();
  const server = useServerSaved();
  const local = useLocalSaved((s) => s.ids);
  const device = useDeviceCards(me.data ? [] : local);
  const loading = me.isLoading || (me.data ? server.isLoading : local.length > 0 && device.isLoading);
  const items = (me.data ? server.data?.items : device.data?.items) ?? [];

  return (
    <>
      <Hero title={t.title} />
      <main className="wrap">
        {/* Only once /api/me answered: not shown to a signed-in visitor for a moment above the loader (useMe pending). */}
        {!me.data && !me.isLoading && on && (
          <div className="saved-note">
            <p>{t.device}</p>
            <SignInButton next="/saved" />
          </div>
        )}
        {loading ? <Loader /> : items.length ? (
          <div className="grid">{items.map((e) => <Card key={e.id} e={e} />)}</div>
        ) : (
          <p className="muted">{t.empty} <Link to="/">{t.browse}</Link></p>
        )}
      </main>
    </>
  );
}
