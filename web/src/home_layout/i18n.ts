// The home sections' texts, Hebrew and English (beside the feature, not in the site-wide i18n). A section's title
// comes from settings home_layout (he / en); these are its fallback when the config has none.
import { useT } from "../ui";
import type { LayoutSection } from "./arrange";

const he = {
  jump: "קפיצה למקטע",
  sections: "מקטעי דף הבית",
  more: (n: number) => (n === 1 ? "עוד שורה כזאת" : `עוד ${n} שורות כאלה`),
  less: "פחות שורות",
  titles: {
    hot: "חם עכשיו", tonight: "הערב והלילה", weekend: "הסופ״ש", holidays: "חגים ועונות", parties: "מסיבות ומועדונים",
    live: "הופעות ומוזיקה", stage: "במה ומסך", out: "יוצאים לבלות", food: "אוכל וקולינריה", family: "משפחה וילדים",
    culture: "תרבות והעשרה", body: "ספורט וגוף", regions: "לפי אזור", deals: "בזול ובחינם", communities: "קהילות",
    more: "עוד דברים",
  } as Record<string, string>,
};

const en: typeof he = {
  jump: "Jump to a section",
  sections: "Home page sections",
  more: (n: number) => (n === 1 ? "One more row like these" : `${n} more rows like these`),
  less: "Fewer rows",
  titles: {
    hot: "Hot right now", tonight: "Tonight and late", weekend: "The weekend", holidays: "Holidays and seasons",
    parties: "Parties and clubs", live: "Concerts and music", stage: "Stage and screen", out: "Going out",
    food: "Food and dining", family: "Family and kids", culture: "Culture and learning", body: "Sport and wellbeing",
    regions: "By region", deals: "Cheap and free", communities: "Communities", more: "More to explore",
  },
};

export function useSectionText() {
  const { lang } = useT();
  const s = lang === "he" ? he : en;
  /** The section's title: the config's in this language, else ours, else its key. */
  const title = (sec: Pick<LayoutSection, "key" | "he" | "en">) => sec[lang] || s.titles[sec.key] || sec.key;
  return { s, title, lang };
}
