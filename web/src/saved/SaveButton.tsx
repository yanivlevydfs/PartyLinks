// The heart on an event: save it, or take it back. A signed-out visitor gets the sign-in popup, and the
// event is saved when they come back from Google (?save_event=<id>, handled by the header's SavedLink).
import { useState } from "react";
import { SignInSheet, returnTo } from "../accounts/SignInSheet";
import { useAccountsOn, useMe } from "../accounts/useMe";
import { HeartIcon } from "../anim/AnimatedIcons";
import { useSavedText } from "./i18n";
import { useSaved } from "./useSaved";
import "./saved.css";

export const SAVE_EVENT = "save_event";

export function SaveButton({ eventId, large = false }: { eventId: string; large?: boolean }) {
  const t = useSavedText();
  const on = useAccountsOn();
  const me = useMe();
  const { isSaved, toggle } = useSaved();
  const [ask, setAsk] = useState(false);
  const saved = isSaved(eventId);
  const press = () => {
    if (on && !me.data && !me.isLoading) return setAsk(true);
    void toggle(eventId); // accounts off (localhost without Google): kept on the device
  };
  return (
    <>
      <button
        type="button"
        className={"save-btn" + (saved ? " on" : "") + (large ? " large" : "")}
        aria-pressed={saved}
        aria-label={saved ? t.unsave : t.save}
        title={saved ? t.unsave : t.save}
        onClick={(ev) => { ev.preventDefault(); ev.stopPropagation(); press(); }}
      >
        <HeartIcon on={saved} size={large ? 22 : 18} />
      </button>
      {ask && <SignInSheet title={t.signInTitle} text={t.signInText} next={returnTo(SAVE_EVENT, eventId)} onClose={() => setAsk(false)} />}
    </>
  );
}
