// The row filter's texts, Hebrew and English (kept beside the feature, not in the site-wide i18n).
import { useT } from "../ui";

const heRows = (n: number) => (n === 1 ? "שורה אחת" : `${n} שורות`);
const enRows = (n: number) => `${n} row${n === 1 ? "" : "s"}`;

const he = {
  title: "מה בא לכם לראות?",
  hint: "בחרו נושאים או חפשו שורה, רק מה שמעניין אתכם יישאר",
  search: "חיפוש שורה: טכנו, ילדים, ירושלים…",
  searchLabel: "חיפוש שורה בדף הבית",
  clearSearch: "ניקוי החיפוש",
  themes: "נושאים",
  rows: heRows,
  shown: (n: number, of: number) => (n === of ? `כל ${heRows(of)}` : `${n} מתוך ${of} שורות`),
  outOf: (of: number) => `מתוך ${of} שורות`,
  onPage: "שורות בדף",
  clear: "ניקוי הסינון",
  index: "קפיצה לשורה",
  none: "אין שורה כזו.",
  byEvents: (n: number) => `אין שורה בשם הזה, אבל מצאנו אירועים מתאימים ב${heRows(n)}:`,
  searchAll: (q: string) => `🔎 חיפוש „${q}” בכל האירועים`,
  fab: "סינון שורות",
};

const en: typeof he = {
  title: "What do you feel like?",
  hint: "Pick themes or search a row: only what you care about stays",
  search: "Find a row: techno, kids, Jerusalem…",
  searchLabel: "Find a home page row",
  clearSearch: "Clear the search",
  themes: "Themes",
  rows: enRows,
  shown: (n: number, of: number) => (n === of ? `All ${enRows(of)}` : `${n} of ${of} rows`),
  outOf: (of: number) => `of ${of} rows`,
  onPage: "rows on the page",
  clear: "Clear filter",
  index: "Jump to a row",
  none: "No such row.",
  byEvents: (n: number) => `No row by that name, but matching events are in ${enRows(n)}:`,
  searchAll: (q: string) => `🔎 Search “${q}” in all events`,
  fab: "Filter rows",
};

export function useRowFilterText() {
  const { t, lang } = useT();
  return { r: lang === "he" ? he : en, t, lang };
}
