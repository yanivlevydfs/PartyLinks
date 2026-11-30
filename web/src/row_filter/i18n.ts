// The row filter's texts, Hebrew and English (kept beside the feature, not in the site-wide i18n).
import { useT } from "../ui";

const heRows = (n: number) => (n === 1 ? "שורה אחת" : `${n} שורות`);
const enRows = (n: number) => `${n} row${n === 1 ? "" : "s"}`;

const he = {
  site: "חיפוש בכל האתר",
  search: "חיפוש שורה בדף",
  searchLabel: "חיפוש שורה בדף הבית (לא בכל האתר)",
  clearSearch: "ניקוי חיפוש השורות",
  rows: heRows,
  themes: "נושאים",
  clear: "הכל",
  clearAll: "ניקוי הסינון: כל השורות",
  more: (n: number) => `עוד ${n}`,
  index: "קפיצה לשורה",
  back: "חזרה לחיפוש בכל האתר",
  none: "אין שורה כזו בדף.",
  byEvents: (n: number) => `אין שורה בשם הזה, אבל יש אירועים מתאימים ב${heRows(n)}.`,
  searchAll: (q: string) => `🔎 חיפוש „${q}” בכל האתר`,
};

const en: typeof he = {
  site: "Search the whole site",
  search: "Find a row on this page",
  searchLabel: "Find a row on the home page (not the whole site)",
  clearSearch: "Clear the row search",
  rows: enRows,
  themes: "Themes",
  clear: "All",
  clearAll: "Clear the filter: every row",
  more: (n: number) => `${n} more`,
  index: "Jump to a row",
  back: "Back to the site search",
  none: "No such row on this page.",
  byEvents: (n: number) => `No row by that name, but matching events are in ${enRows(n)}.`,
  searchAll: (q: string) => `🔎 Search “${q}” on the whole site`,
};

export function useRowFilterText() {
  const { t, lang } = useT();
  return { r: lang === "he" ? he : en, t, lang };
}
