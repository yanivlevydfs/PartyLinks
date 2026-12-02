// The cards' "coupon" tag (GET /events gives each card its count, partylinks.coupons.routes.group_counts).
import { useCouponText } from "./i18n";
import "./coupons.css";

/** The cards' tag, beside "discount" and "free": this event has community coupons. */
export function CouponTag({ n }: { n?: number }) {
  const t = useCouponText();
  if (!n) return null;
  return <span className="tag coupon" title={t.title}>🏷️ {t.tagN(n)}</span>;
}
