// The row search's matching: Hebrew and English, forgiving of spelling ("טכנוו", "hip hop", "ירושליים", "tehcno").

const FINALS: Record<string, string> = { "ך": "כ", "ם": "מ", "ן": "נ", "ף": "פ", "ץ": "צ" };

/** Lower case, no niqqud, emoji or punctuation, Hebrew final letters as plain ones, doubled ו / י as one. */
export function norm(text: string): string {
  return text
    .toLocaleLowerCase()
    .normalize("NFKD")
    .replace(/[֑-ׇ]/g, "") // niqqud and cantillation
    .replace(/[̀-ͯ]/g, "") // Latin accents
    .replace(/[ךםןףץ]/g, (c) => FINALS[c])
    .replace(/[^\p{L}\p{N}]+/gu, " ") // emoji, ״ ׳ - & ...
    .replace(/וו+/g, "ו")
    .replace(/יי+/g, "י")
    .trim();
}

/** At most one edit apart (a letter missing, extra, changed, or two swapped): "tehcno" ~ "techno". */
function near(a: string, b: string): boolean {
  if (a === b) return true;
  if (Math.abs(a.length - b.length) > 1) return false;
  let i = 0;
  while (i < a.length && i < b.length && a[i] === b[i]) i++;
  if (a.length === b.length) {
    if (a.slice(i + 1) === b.slice(i + 1)) return true; // one changed
    return a[i] === b[i + 1] && a[i + 1] === b[i] && a.slice(i + 2) === b.slice(i + 2); // two swapped
  }
  const [long, short] = a.length > b.length ? [a, b] : [b, a];
  return long.slice(i + 1) === short.slice(i);
}

/** Hebrew prefixes a word may carry: "בירושלים", "למסיבות", "והופעות". */
const PREFIX = /^(ו?(ב|ל|ה|מ|ש|כ)|ו)(?=\p{L}{3})/u;

/** Does this query word appear in the text's words (as a word's start, or one edit from it once 4+ letters)? */
function wordIn(q: string, words: string[], joined: string): boolean {
  if (q.length >= 3 && joined.includes(q)) return true; // "בר" alone is in too many words: those must start with it
  const bare = q.replace(PREFIX, "");
  return words.some((w) => {
    const stem = w.replace(PREFIX, "");
    for (const x of [w, stem]) {
      if (x.startsWith(q) || x.startsWith(bare)) return true;
      if (q.length >= 4 && (near(q, x.slice(0, q.length)) || near(q, x) || (bare.length >= 4 && near(bare, x.slice(0, bare.length))))) return true;
    }
    return false;
  });
}

/** A prepared haystack: its words, and all of it without spaces ("hip hop" finds "hiphop" and back). */
export interface Haystack { words: string[]; joined: string }
export function haystack(...texts: string[]): Haystack {
  const all = norm(texts.join(" "));
  return { words: all.split(" ").filter(Boolean), joined: all.replace(/ /g, "") };
}

/** Every word of the query is found (any order). An empty query matches everything. */
export function matches(query: string, hay: Haystack): boolean {
  const words = norm(query).split(" ").filter(Boolean);
  if (!words.length) return true;
  if (words.length > 1 && hay.joined.includes(words.join(""))) return true;
  return words.every((q) => wordIn(q, hay.words, hay.joined));
}
