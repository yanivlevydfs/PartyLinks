// Right after an alert is saved (SaveAlertButton): "also on my phone?" - one tap turns push on for this device.
// Shown only when the server has push and this browser can take it but has it off; asks nothing by itself.
import { useState } from "react";
import { usePush } from "./usePush";
import { usePushText } from "./PushPanel";

export default function PushOffer() {
  const t = usePushText();
  const push = usePush();
  const [done, setDone] = useState<"" | "on" | "refused" | "failed">("");
  if (done === "on") return <span className="push-offer ok" role="status">✓ {t.on}</span>;
  if (!push.available || push.state !== "off") return null;
  const enable = async () => {
    try {
      setDone((await push.enable()) ? "on" : "refused");
    } catch {
      setDone("failed");
    }
  };
  return (
    <span className="push-offer">
      <button type="button" className="link-btn" disabled={push.busy} onClick={enable}>{t.offer}</button>
      {done && <small role="alert">{done === "refused" ? t.refused : t.failed}</small>}
    </span>
  );
}
