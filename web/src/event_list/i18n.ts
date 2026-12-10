// The full event list's texts (EventList.tsx), Hebrew and English, kept beside the feature.
import { useT } from "../ui";

const he = {
  sortTrending: "פופולרי",
  sortPriceUp: "מחיר: מהזול",
  sortPriceDown: "מחיר: מהיקר",
  sortNew: "נוספו לאחרונה",
  sortDate: "תאריך",
  filters: "סינון",
  toTop: "חזרה למעלה",
  today: "היום",
  tomorrow: "מחר",
  noDate: "בלי תאריך",
  shown: (n: number, of: number) => `מוצגים ${n.toLocaleString("he-IL")} מתוך ${of.toLocaleString("he-IL")}`,
  capped: "הגעתם לסוף הרשימה שאפשר לגלול. צמצמו בסינון (תאריך, אזור, קטגוריה) כדי לראות עוד.",
  soldOut: "אזל",
  free: "חינם",
};

const en: typeof he = {
  sortTrending: "Popular",
  sortPriceUp: "Price: low to high",
  sortPriceDown: "Price: high to low",
  sortNew: "Recently added",
  sortDate: "Date",
  filters: "Filters",
  toTop: "Back to top",
  today: "Today",
  tomorrow: "Tomorrow",
  noDate: "No date",
  shown: (n: number, of: number) => `Showing ${n.toLocaleString("en")} of ${of.toLocaleString("en")}`,
  capped: "That's as far as the list scrolls. Narrow it with the filters (date, area, category) to see more.",
  soldOut: "Sold out",
  free: "Free",
};

export function useListText() {
  return useT().lang === "he" ? he : en;
}
