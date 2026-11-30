// The row filter's texts, Hebrew and English (kept beside the feature, not in the site-wide i18n).
import { useT } from "../ui";

const heRows = (n: number) => (n === 1 ? "שורה אחת" : `${n} שורות`);
const enRows = (n: number) => `${n} row${n === 1 ? "" : "s"}`;

const he = {
  site: "חיפוש בכל האתר: אירוע, אמן, מקום…",
  search: "חיפוש שורה בדף: טכנו, ילדים…",
  searchLabel: "חיפוש שורה בדף הבית (לא בכל האתר)",
  clearSearch: "ניקוי חיפוש השורות",
  themes: "נושאים",
  rows: heRows,
  clear: "הכל",
  clearAll: "ניקוי הסינון: כל השורות",
  more: (n: number) => `עוד ${n}`,
  index: "קפיצה לשורה",
  none: "אין שורה כזו בדף.",
  byEvents: (n: number) => `אין שורה בשם הזה, אבל יש אירועים מתאימים ב${heRows(n)}.`,
  searchAll: (q: string) => `🔎 חיפוש „${q}” בכל האתר`,
  fab: "שורות",
};

const en: typeof he = {
  site: "Search the whole site: event, artist, venue…",
  search: "Find a row here: techno, kids…",
  searchLabel: "Find a row on the home page (not the whole site)",
  clearSearch: "Clear the row search",
  themes: "Themes",
  rows: enRows,
  clear: "All",
  clearAll: "Clear the filter: every row",
  more: (n: number) => `${n} more`,
  index: "Jump to a row",
  none: "No such row on this page.",
  byEvents: (n: number) => `No row by that name, but matching events are in ${enRows(n)}.`,
  searchAll: (q: string) => `🔎 Search “${q}” on the whole site`,
  fab: "Rows",
};

export function useRowFilterText() {
  const { t, lang } = useT();
  return { r: lang === "he" ? he : en, t, lang };
}
