# תוכנית SEO / GEO / AEO ל-SPOTX

> נכתב 30.10.2026. סטטוס עודכן 6.12.2026 (שעון ישראל): מה שבוצע נמחק מהתוכנית ומתואר ב-[seo-and-blog.md](seo-and-blog.md).
> כלל הבית: כל שינוי SEO נשען על התיעוד של Google (developers.google.com/search) ונבדק מולו (Rich Results Test, URL Inspection, Search Console) לפני ואחרי.
> כל שינוי שעובר על כל הטבלה (sitemap, דפי נחיתה, llms.txt) נמדד בגודל של פרודקשן לפני push.

מקרא: **מאמץ** S = עד חצי יום · M = יום עד שלושה · L = שבוע ומעלה. **השפעה** גבוהה / בינונית / נמוכה.

## סטטוס (6.12.2026)

**בוצע** (נבדק בקוד):

| פריט | מה נעשה | commit |
| --- | --- | --- |
| Q1 / G1 | "מקומות" (פתוח היום: ברים, האפי האוור, אטרקציות) מחוץ ל-sitemap ומחוץ ל-Event JSON-LD; דף מקום עם סימון של מקום ושעות | `4a81504`, `67a83e6` |
| Q2 / G12 | תשובת "לאן יוצאים" עם ספירה אמיתית (לא תקרת 500) ואירועים פופולריים כדוגמה | `4a81504` |
| Q3 / G2 | `@type` לפי קטגוריה (`event_hubs.EVENT_TYPES`) | `f59891d` |
| Q6 / G13 | Organization ב-`@graph` עם `sameAs` (כרגע רק t.me/spotxilbot), `contactPoint`, `alternateName` | `5d5156a` |
| Q8 (חלקי) | `/llms-full.txt` ו-`/llms/events/<יום>.md` לכל האירועים; פידים לפי עיר וז׳אנר | `28b3569`, `feedf06` |
| M1 (חלקי) | דף אירוע מקושר לכל דפי הנחיתה שלו, breadcrumb, פסקת תשובה אחת בראש הדף | `f59891d` |
| M2 (חלקי) | דפי מחיר `/price/...`; דפי חגים `/holiday/<key>` ו-`/holidays` עם FAQ ו-ItemList מלא | `a20c8d7`, `28b3569` |
| M4 (חלקי) | דף `/about`; בפוסטים: פסקת פתיחה שעונה, תאריך "עודכן", `speakable` | `7437a2d` |
| L1 (חלקי) | כתובות קצרות לדפי מקום ואמן `/v/<code>`, `/a/<code>` עם 301 מהישנות | `a4a61bd` |
| L2 (חלקי) | כל פוסט גם כ-Markdown ב-`/blog/<slug>.md`, מקושר מ-llms.txt | `7437a2d` |
| דף הבית (6.12) | כותרת ותיאור לשאילתות כלליות ("אירועים ומסיבות בישראל: לאן יוצאים הערב?"); תפריט ה-SSR נפתח בהערב, סופ״ש, 5 סוגי אירועים ו-5 ערים, כדי ש-sitelinks יובילו לשם ולא לאירועים בודדים; `alternateName` בעברית ובאנגלית (ספוטאקס, ספוט אקס, Spot X, ספוקס, SPOX, הדומיין) | ראו [seo-and-blog.md](seo-and-blog.md#home-page-search-intent-site-name-and-sitelinks) |
| הערת GEO | בוטי החיפוש של מנועי ה-AI (OAI-SearchBot, Claude-SearchBot, PerplexityBot, Applebot) נבנים על המשבצת של מנועי החיפוש ולא מקבלים 503 מהיר | `bb4c8eb`, `4cdc983` |

**פתוח:** Q3 (שאר הסעיף), Q4, Q5, Q7 (Bing), M1 (שאר), M2 (שאר), M3, M5, M6, M7, M8, L1 (שאר), L2 (שאר), L3 עד L8. פירוט בהמשך.

---

## רקע


**ב-Google, תוצאות אירועים עשירות (Event rich results) לא זמינות בישראל ולא בעברית.** לפי התיעוד, החוויה זמינה רק באוסטרליה, ברזיל, קנדה, גרמניה, הודו, אמריקה הלטינית, ספרד, בריטניה וארה״ב ([Event structured data, עודכן 2026-09-08](https://developers.google.com/search/docs/appearance/structured-data/event)). ה-JSON-LD שלנו עדיין שווה הרבה: הוא עוזר להבנת הדף, ל-Bing ולמנועי AI, ולדפים באנגלית שגולשים מחו״ל רואים. אבל הצמיחה ב-Google בעברית תבוא מדפי נחיתה, מתוכן ומקישורים נכנסים, ולא מכרטיסי אירוע בתוצאות החיפוש.

## פערים פתוחים

| # | פער | ראיה | מקור Google |
| --- | --- | --- | --- |
| G3 | `performer` = המקום (Organization "Hameretz 2") כשאין ליינאפ | אותו דף | [Event: performer = Person/PerformingGroup](https://developers.google.com/search/docs/appearance/structured-data/event) |
| G4 | `address` עם `streetAddress: null`, `addressLocality: null` (ה-null-ים המקוננים לא מנוקים) | אותו דף | [Event: location.address required](https://developers.google.com/search/docs/appearance/structured-data/event) |
| G5 | תמונה אחת בלי יחסי 16:9 / 4:3 / 1:1, ובלי וידוא רוחב של 720px ומעלה | `"image": ["https://spotx.fun/images/16058"]` | [Event: image](https://developers.google.com/search/docs/appearance/structured-data/event) |
| G6 | `eventStatus` תמיד `EventScheduled`; אין Cancelled/Postponed/Rescheduled | `event_jsonld()` | אותו דף, סעיף eventStatus |
| G7 | `inLanguage: "he"` קבוע, גם כשהתיאור באנגלית וגם בגרסת `?lang=en` | `event_jsonld()` | sd-policies (התאמה לתוכן הגלוי) |
| G8 | lastmod לא אמין (last_seen_at) | `sitemap_urls()` | [Build a sitemap](https://developers.google.com/search/docs/crawling-indexing/sitemaps/build-sitemap) |
| G9 | חלקי ה-sitemap מעורבבים (אירועים, דפי נחיתה, מקומות ואמנים יחד), ולכן אי אפשר לראות ב-Search Console כמה מכל סוג אונדקס | `sitemap-1.xml` מתחיל ב-`/`, `/map`... | [Sitemaps report](https://support.google.com/webmasters/answer/7451001) |
| G10 | אין ETag / Last-Modified / 304 לדפי HTML (רק לתמונות) | `api.py:1336-1347`; headers של דף הבית בלי ETag | [Crawl budget: support 304](https://developers.google.com/search/docs/crawling-indexing/large-site-managing-crawl-budget) |
| G11 | תוכן דק / משוכפל בדף אירוע: התיאור הוא טקסט המוכר מילה במילה (אותו טקסט קיים באתר הכרטיסים ובאתרים מתחרים), ואין תוכן ייחודי משלנו (מזג אוויר, איך מגיעים, אירועים דומים, ז׳אנר) ב-SSR | `.ssr` של דף אירוע חי | [Helpful content](https://developers.google.com/search/docs/fundamentals/creating-helpful-content) |
| G14 | פוסטים קצרים מדי (למשל `what-to-do-this-weekend`: wordCount 200, "1 דקות קריאה"), author = Organization ו-dateModified קבוע | דף בלוג חי | [Helpful content: E-E-A-T, "who/how/why"](https://developers.google.com/search/docs/fundamentals/creating-helpful-content) |
| G15 | `llms.txt` שוקל 405KB ו-2,543 שורות (400 אירועים). Google לא משתמש בו בכלל ("You don't need to create new machine readable files, AI text files"), והתקן של llmstxt.org מכוון לסיכום קצר | `/llms.txt` חי | [AI features](https://developers.google.com/search/docs/appearance/ai-features), [llmstxt.org](https://llmstxt.org) |
| G16 | אין נתוני Core Web Vitals מתועדים (CrUX/RUM) ואין מעקב; דף הבית לא במטמון לקח 3.9 שנ׳ ל-TTFB; origin באמסטרדם (Railway ams1) | בדיקה חיה | [Core Web Vitals](https://developers.google.com/search/docs/appearance/core-web-vitals) |
| G17 | 5xx בזמן deploy: 502 רגעי (30.10.2026), ומאז כל deploy מביא 10–15 דקות של 503 (מטמון קר ו-~50 מקורות שעולים מחדש, 12.2026). אם Googlebot פוגש 5xx לעתים קרובות, הוא מאט את הסריקה. לבדוק ב-Search Console > Crawl stats > By response אם Googlebot עצמו קיבל 503 | בדיקה חיה | [HTTP status codes and Googlebot](https://developers.google.com/search/docs/crawling-indexing/http-network-errors) |
| G18 | אין אותות מחוץ לאתר: אין Wikidata, כמעט אין backlinks, אין ערוצים חברתיים מקושרים (Google Business Profile לא רלוונטי, ראו L3) | `site.same_as` = רק t.me/spotxilbot (6.12.2026) |
| G19 | התוצאה לחיפוש "spotx" שייכת למוצרים אחרים (SpotX ל-Spotify, פלטפורמת פרסום SpotX); בחיפוש "spotx.fun" ה-sitelinks היו דף מקום ואירועים בודדים | חיפוש חי, 6.12.2026 | [Sitelinks](https://developers.google.com/search/docs/appearance/sitelinks), [Site names](https://developers.google.com/search/docs/appearance/site-names) | [Organization](https://developers.google.com/search/docs/appearance/structured-data/organization) |

---

## מפת דרכים (רק מה שפתוח)

### Quick wins

#### Q3. לתקן את Event JSON-LD לפי המסמך
- **מה:**
  - `performer` רק מליינאפ אמיתי (`Person`/`PerformingGroup`), ולא המקום;
  - ניקוי null-ים מקוננים ב-`address` (`seo._place` עדיין שולח `streetAddress` / `addressLocality` ריקים כ-null, 1.12.2026); `addressLocality` מהעיר המזוהה (geo.py) כשחסר;
  - `inLanguage` לפי שפת התיאור;
  - `eventStatus` מהמקור כשהוא קיים (cancelled/postponed), ואם אירוע בוטל: להשאיר את הדף עם `EventCancelled` עד התאריך, ולא 410 מיידי. התיעוד אומר "change only the status, don't remove startDate".
- **למה:** [Event structured data](https://developers.google.com/search/docs/appearance/structured-data/event); [sd-policies: התאמה לתוכן](https://developers.google.com/search/docs/appearance/structured-data/sd-policies). גם בלי rich result בישראל, זה מה ש-Bing, Gemini ו-ChatGPT קוראים. Bing תומך ב-Event ([Bing markup](https://www.bing.com/webmasters/help/marking-up-your-site-with-structured-data-3a93e731)).
- **מאמץ:** S–M · **השפעה:** בינונית
- **מדידה:** לפי כלל הבית, כל האירועים עוברים ולידציה: סקריפט שמריץ על כל ~28 אלף האירועים את הבדיקות (שדות חובה, אין null, type תואם קטגוריה), ועוד [Rich Results Test](https://search.google.com/test/rich-results) על 20 דוגמאות מכל מקור. Search Console > Enhancements > Events (בעיקר דפי `?lang=en`).

#### Q4. lastmod אמיתי
- **מה:** עמודה `content_changed_at` שמתעדכנת רק כשמשתנה שדה שמוצג בדף (כותרת, תאריך, מקום, מחירים, זמינות, תמונה, ליינאפ). lastmod = הערך הזה. לדפי נחיתה: התאריך שבו רשימת האירועים השתנתה בפועל, ולא "היום" קבוע.
- **למה:** [Build a sitemap: lastmod](https://developers.google.com/search/docs/crawling-indexing/sitemaps/build-sitemap) ("consistently and verifiably accurate").
- **מאמץ:** M (עמודה + עדכון ב-upsert + עדכון `docs/database.md` לפי הכלל) · **השפעה:** גבוהה לקצב הגילוי של אירועים חדשים ועדכונים
- **מדידה:** Settings > Crawl stats: יחס "Refresh" ל-"Discovery", זמן מפרסום אירוע עד אינדוקס (URL Inspection על מדגם).

#### Q5. לפצל את ה-sitemap לפי סוג
- **מה:** `sitemap-events-N.xml`, `sitemap-landing.xml`, `sitemap-venues.xml`, `sitemap-artists.xml`, `sitemap-blog.xml` תחת אותו אינדקס. בלי שינוי בתוכן.
- **למה:** Search Console מציג אינדוקס לכל sitemap בנפרד ([Sitemaps report](https://support.google.com/webmasters/answer/7451001)), וכך רואים איזה סוג דף לא נכנס לאינדקס. הגשה אוטומטית אפשרית דרך [Search Console Sitemaps API](https://developers.google.com/webmaster-tools/v1/sitemaps).
- **מאמץ:** S · **השפעה:** בינונית (מדידה)
- **מדידה:** Sitemaps report, Discovered/Indexed לכל קובץ.

#### Q7. Search Console + Bing Webmaster: לוודא את הבסיס
- **מה:** לאמת את `spotx.fun` כ-Domain property (DNS); להגיש את ה-sitemap; לפתוח ב-Bing Webmaster Tools (ייבוא מ-GSC) ולהפעיל את דוח **AI Performance**, שמציג ציטוטים ב-Copilot ובסיכומי AI של Bing (public preview מפברואר 2026, [Search Engine Land](https://searchengineland.com/bing-webmaster-tools-testing-new-ai-performance-report-468039)). אימות Google מוגדר (`site.verification.google`); של Bing ו-Yandex ריק בהגדרות (1.12.2026).
- **למה:** [AI features: verify in Search Console](https://developers.google.com/search/docs/appearance/ai-features); תנועת AI Overviews / AI Mode נספרת תחת "Web" ב-Performance.
- **מאמץ:** S · **השפעה:** גבוהה (בלי זה אין מדידה)

### תוך 30 יום

#### M1. דף אירוע עם תוכן ייחודי
- **מה:** בתוך ה-SSR של כל אירוע להוסיף בלוקים שלנו, מנתונים שכבר יש:
  - **סיכום קצר בעברית** (מי, מה, איפה, מתי, כמה, גיל), בנוי מהשדות, בראש הדף. זו פסקת התשובה ש-AI מצטט;
  - **מזג אוויר** (`weather.py` קיים, ולפי הכלל כל אירוע עם מקום מציג מזג אוויר);
  - **"איך מגיעים"** (כתובת, מפה, אזור/שכונה);
  - **אירועים דומים** (אותו ז׳אנר/מקום/ערב) וקישורים לדף העיר×ז׳אנר ולדף המקום;
  - **השוואת מחירים** כשאותו אירוע נמכר ביותר מאתר אחד (dedup כבר מקשר). זה ערך ייחודי שאין למוכרים עצמם;
  - את תיאור המוכר לקצר לתקציר עם "המשך במוכר", במקום 2,000 תווים מועתקים.
- **למה:** [Helpful content: "provide original information… substantial value compared to other pages"](https://developers.google.com/search/docs/fundamentals/creating-helpful-content); [Links crawlable](https://developers.google.com/search/docs/crawling-indexing/links-crawlable) לקישור פנימי.
- **מאמץ:** M · **השפעה:** גבוהה (זה ההבדל בין אגרגטור דק לבין מקור)
- **מדידה:** GSC Performance על `/e/` (impressions/clicks), Page indexing ("Crawled - currently not indexed" אמור לרדת), GA4 engagement ו-click-out ל-`/go/`.

#### M2. דפי נחיתה חסרים לשאילתות עם כוונה ברורה
מומלץ להוסיף (רק עם סף מינימום אירועים ו-intro ייחודי לכל דף, כדי לא להיחשב scaled content):

| דף מוצע | שאילתה בעברית | הערות |
| --- | --- | --- |
| `/tomorrow`, `/city/<c>/tomorrow` | "מה עושים מחר", "מסיבות מחר בתל אביב" | מתבסס על WHENS הקיים |
| `/thursday`, `/friday`, `/saturday` (+עיר) | "מסיבות שישי בתל אביב", "מה עושים במוצאי שבת" | חמישי ושישי הם לילות השיא |
| `/this-week`, `/genre/live/this-week` | "הופעות השבוע", "מה קורה השבוע" | |
| `/free`, `/city/<c>/free` | "אירועים בחינם", "מה עושים בחינם בתל אביב" | יש פוסט, אין דף נחיתה חי |
| `/city/tel-aviv/area/<florentin…>` | "מסיבות בפלורנטין", "ברים ביפו" | `area` כבר קיים ב-API |
| `/city/<c>/g_kids` בתפריטים | "מה עושים עם ילדים בסופ״ש" | `/genre/g_kids` קיים ומקושר מתפריט דף הבית (6.12.2026); נשאר לקשר את דפי העיר×ילדים |
| `/month/<yyyy-mm>` | "אירועים בנובמבר 2026" | במקום פוסט חודשי ידני |

- **למה:** [Helpful content](https://developers.google.com/search/docs/fundamentals/creating-helpful-content); [Spam policies: scaled content abuse](https://developers.google.com/search/docs/essentials/spam-policies), ולכן הסף והטקסט הייחודי. ניווט פנים (faceted) רק בדפים שהוגדרו, לא כל צירוף פילטרים ([Faceted navigation](https://developers.google.com/search/docs/crawling-indexing/crawling-managing-faceted-navigation)).
- **שינוי בכל המשטחים:** כל דף חדש מגיע גם לפילטר, לחידון, למפה, לבלוג, ל-i18n ול-llms.txt.
- **מאמץ:** M–L · **השפעה:** גבוהה
- **מדידה:** GSC queries לכל דף חדש; Position/CTR אחרי 4–8 שבועות.

#### M3. מחקר מילות מפתח בעברית מנתונים אמיתיים
- **מה:** לא לנחש נפחים. (1) ייצוא שאילתות מ-GSC (16 חודשים), סינון של impressions גבוהים ב-position 8–30, ואלה ההזדמנויות; (2) [Google Keyword Planner](https://ads.google.com/home/tools/keyword-planner/) לישראל/עברית; (3) [Google Trends](https://trends.google.com/trends/explore?geo=IL) לעונתיות (חגים, קיץ, פסטיבלים). צריך לכסות וריאנטים: "סופ״ש / סופש / סוף שבוע", "מסיבות / מסיבה / ליינים", "הופעות / הופעה חיה", "היום / הערב / הלילה".
- **מועמדים לבדיקה:** מה עושים הערב · מה עושים בסופ״ש · מסיבות היום בתל אביב · הופעות השבוע · מסיבות טכנו · מסיבות טבע · סטנדאפ הערב · אירועים בחינם · מה עושים עם ילדים · מסיבות סילבסטר 2026 · מסיבות חנוכה · הופעות בקיסריה · מה עושים בחיפה/ירושלים/באר שבע · מסיבות 18+ · מסיבות להט״ב · ליין חמישי.
- **מאמץ:** S (חוזר כל חודש) · **השפעה:** גבוהה (מכוון את M2 ואת הבלוג)
- **מדידה:** טבלת מילים מול דף יעד מול מיקום, פעם בחודש.

#### M4. בלוג: עומק, מחבר, רעננות
- **מה:**
  - להאריך פוסטים "דקים" (פחות מ-600 מילים) עם ידע אמיתי: מחירים טיפוסיים, שעות, קוד לבוש, תחבורה, מקומות מומלצים לפי שכונה;
  - **מחבר אנושי** עם דף מחבר (`/about/<name>`) ו-`author: Person` בפוסטים;
  - `dateModified` אמיתי כשהטקסט נערך (לא כשרשימת האירועים מתעדכנת לבד);
  - דף `/about` שמסביר מי אנחנו, איך נאספים הנתונים, באיזו תדירות ומאילו אתרים. זה ה-"how" שGoogle מבקש.
  כל פוסט גם באנגלית, לפי הכלל.
- **למה:** [Helpful content: Who / How / Why, E-E-A-T](https://developers.google.com/search/docs/fundamentals/creating-helpful-content); [Article structured data: author](https://developers.google.com/search/docs/appearance/structured-data/article).
- **מאמץ:** M (תוכן) · **השפעה:** בינונית–גבוהה
- **מדידה:** GSC לכל פוסט; ציטוטים ב-AI.

#### M5. 304 / ETag לדפי HTML
- **מה:** ETag = hash של ה-HTML שבמטמון (`html_cache` כבר מחזיק bytes), ו-304 ב-`If-None-Match`.
- **למה:** [Crawl budget: "support 304"](https://developers.google.com/search/docs/crawling-indexing/large-site-managing-crawl-budget); זה חוסך משאבי סריקה ב-~125 אלף URL.
- **מאמץ:** S · **השפעה:** בינונית
- **מדידה:** Crawl stats > By response: חלק ה-304 עולה.

#### M6. Core Web Vitals: למדוד ואז לתקן
- **מה:**
  - שליחת [web-vitals](https://github.com/GoogleChrome/web-vitals) ל-GA4 (LCP/INP/CLS לפי סוג דף), כלומר נתוני RUM;
  - דוח CWV ב-GSC ו-[PageSpeed Insights](https://pagespeed.web.dev/) לדפים `/`, `/e/<code>`, `/tonight`, `/city/tel-aviv`;
  - בדיקת מסך ה-boot: הוא מכסה את התוכן עד שה-React מצייר. אם LCP נדחה בגללו, לקצר אותו או להציג את ה-SSR במקומו;
  - שקילת cache ב-Cloudflare לדפי HTML לכמה דקות (כרגע `cf-cache-status: DYNAMIC`, origin באמסטרדם) כדי לקצר את ה-TTFB לגולשים בישראל.
- **למה:** [Core Web Vitals](https://developers.google.com/search/docs/appearance/core-web-vitals), [Page experience](https://developers.google.com/search/docs/appearance/page-experience). CWV הם חלק מאותות הדירוג, לא העיקר: לתקן רק אם הם "Poor/Needs improvement".
- **מאמץ:** S למדידה, M לתיקון · **השפעה:** בינונית
- **מדידה:** GSC Core Web Vitals report (URL groups), CrUX.

#### M7. תמונות אירוע ל-Google
- **מה:** להגיש לכל אירוע שלושה חיתוכים (16:9, 4:3, 1:1) ברוחב 1200px ומעלה, מאותה תמונה מקורית (לא artwork שנוצר, לפי הכלל), עם סיומת `.webp` ב-URL; ב-`image` ב-JSON-LD רק אם המקור גדול מספיק.
- **למה:** [Event: image](https://developers.google.com/search/docs/appearance/structured-data/event); [Google Images best practices](https://developers.google.com/search/docs/appearance/google-images); Discover דורש תמונות של 1200px ומעלה ([Discover](https://developers.google.com/search/docs/appearance/google-discover)).
- **מאמץ:** M · **השפעה:** בינונית (Images, Discover, אירועים באנגלית)

#### M8. יציבות: אפס 5xx בזמן deploy
- **מה:** health check ו-zero-downtime ב-Railway (שירות ישן נשאר עד שהחדש עונה), וניטור 5xx לדפים ציבוריים.
- **למה:** [HTTP status codes and Googlebot](https://developers.google.com/search/docs/crawling-indexing/http-network-errors): 5xx חוזרים מורידים את קצב הסריקה.
- **מאמץ:** S–M · **השפעה:** בינונית
- **מדידה:** Crawl stats > Host status (Server connectivity).

### תוך 90 יום

#### L1. דפי מקום ואמן כישויות אמיתיות
- **מה:** דף מקום עם כתובת מלאה, מפה, שעות (כשיש), "מה בדרך כלל יש פה" (ז׳אנרים, מחיר ממוצע, גיל), אירועים קרובים וקישור לאתר הרשמי (`sameAs`); `@type` מדויק (`NightClub`, `BarOrPub`, `MusicVenue`, `PerformingArtsTheater`). דף אמן עם `MusicGroup`/`Person`, ז׳אנר, `sameAs` ל-Spotify/Instagram (`artistdb.py` קיים) והופעות קרובות. (הכתובות הקצרות `/v/<code>`, `/a/<code>` עם 301 מהישנות כבר קיימות.)
- **למה:** [Helpful content](https://developers.google.com/search/docs/fundamentals/creating-helpful-content); [URL structure](https://developers.google.com/search/docs/crawling-indexing/url-structure) ("simple, descriptive words"); [Redirects](https://developers.google.com/search/docs/crawling-indexing/301-redirects).
- **מאמץ:** L · **השפעה:** גבוהה (שאילתות "<מועדון> אירועים", "<אמן> הופעות", שהן נפח חיפוש גדול בעברית)

#### L2. GEO/AEO: תוכן שמצוטט
מה מצוטט בפועל במנועי תשובות לשאילתות "מה עושים…": דף שעונה בפסקה הראשונה, עם נתונים מספריים טריים, תאריך עדכון גלוי ורשימה מובנית. ב-SPOTX זה אומר:
- **פסקת תשובה** בראש כל דף נחיתה ("הערב בתל אביב: 84 אירועים; הבולטים: X ב-Y (22:00, ₪80), Z…; 6 בכניסה חופשית"), מחושבת ונכונה (Q2);
- **"עודכן לאחרונה: 30/10 14:05"** גלוי בכל דף נחיתה ובכל פוסט חי;
- **טבלאות** (שעה · אירוע · מקום · מחיר) ב-SSR, שהן מבנה קל לחילוץ;
- **דפי "מדריך"** עם עובדות יציבות (שכונות, קוד לבוש, תחבורה בלילה, גילאי כניסה), כי AI מצטט עובדות כאלה;
- **נתונים מקוריים:** דוח חודשי "מדד חיי הלילה" (כמה אירועים, מחיר ממוצע לכרטיס לפי ז׳אנר/עיר, ערים צומחות). זה גם חומר יחסי ציבור (L4).
- **למה:** Google: "no special optimizations… SEO fundamentals apply; keep important content in text form" ([AI features](https://developers.google.com/search/docs/appearance/ai-features)). ChatGPT search נשען על OAI-SearchBot ועל אינדקס Bing ([OpenAI bots](https://platform.openai.com/docs/bots)), ו-Perplexity על PerplexityBot ([Perplexity bots](https://docs.perplexity.ai/guides/bots)). כולם פתוחים ב-robots, ובוטי החיפוש שלהם נבנים על המשבצת של מנועי החיפוש (`api.search_agents`).
- **מאמץ:** M–L · **השפעה:** גבוהה
- **מדידה:** [מדידה: ציטוטים ב-AI](#מדידה-ציטוטים-ב-ai).

#### L3. ישות מותג ו-Knowledge Panel
- **מה:**
  1. ערך ב-**Wikidata** ל-SPOTX (אתר, מייסד, תאריך, תחום, פרופילים), ולקשר אותו ב-`sameAs`;
  2. פרופילים עקביים באותו שם ולוגו בכל רשת, כל אחד ב-`site.same_as`;
  3. **השם:** "spotx" לבד תפוס בגוגל (SpotX ל-Spotify, פלטפורמת פרסום). מטרה ריאלית: לזכות ב-"ספוטאקס", "SPOX", "spotx.fun" ו-"spotx אירועים". ה-`alternateName` כבר מכסה אותם (6.12.2026); את השאר בונים אזכורים עם השם והדומיין יחד ("SPOTX (spotx.fun)") בכל פרופיל, כתבה ושיתוף;
  4. אזכורים בתקשורת (L4), שהם מה שבונה ישות;
  5. Knowledge Panel יופיע מעצמו כשיש מספיק אותות. אחרי שמופיע, אפשר לתבוע אותו (claim).
- **Google Business Profile: לא רלוונטי.** GBP מיועד לעסקים עם מגע פנים-אל-פנים עם לקוחות. עסק אונליין בלבד לא זכאי ([Business Profile guidelines](https://support.google.com/business/answer/3038177)), ופתיחה בכל זאת מסתכנת בהשעיה.
- **מאמץ:** M (מתמשך) · **השפעה:** בינונית–גבוהה לטווח ארוך
- **מדידה:** חיפושי מותג ב-GSC ("spotx", "ספוטאקס", "spox"); שם האתר שגוגל מציג; הופעת Knowledge Panel.

#### L4. קישורים נכנסים ויחסי ציבור (בלי לקנות קישורים)
- **מה:**
  - **מדיה:** פיץ׳ ל-Time Out תל אביב, Ynet בילויים, Mako, הארץ גלריה, Walla תרבות, Secret Tel Aviv, ערוצי טלגרם וחדשות עירוניות, עם "מדד חיי הלילה" החודשי (נתון מקורי שעיתונאים מצטטים ומקשרים) ועם "מה עושים בסופ״ש" כמקור קבוע לטורים;
  - **מקומות ומפיקים:** "Featured on SPOTX" / ווידג׳ט "האירועים הבאים שלנו" שמקום יכול להטמיע (iframe או JS עם קישור חזרה). ערך אמיתי למקום, קישור טבעי לנו;
  - **עיריות ומתנ״סים** (כבר מקורות: munievents, matnasnet): להציע להם עמוד "כל האירועים בעיר" שמקשר;
  - **אוניברסיטאות / אגודות סטודנטים:** לוח אירועי סטודנטים;
  - **אסור:** קניית קישורים, החלפות קישורים בהיקף, PBN ([Spam policies: link spam](https://developers.google.com/search/docs/essentials/spam-policies#link-spam)). קישורים ממומנים או משותפים מסמנים `rel="sponsored"` ([Qualify outbound links](https://developers.google.com/search/docs/crawling-indexing/qualify-outbound-links)).
- **מאמץ:** L (מתמשך) · **השפעה:** גבוהה. זה החסם הגדול ביותר לדירוג בעברית מול המתחרים הוותיקים.
- **מדידה:** GSC > Links (Top linking sites, נספר כל חודש); referral traffic ב-GA4; אזכורי מותג.

#### L5. רשתות חברתיות ו-WhatsApp
- **מה:**
  - **ערוץ WhatsApp** "מה עושים הסופ״ש" (שלישי/חמישי) עם 5–8 אירועים וקישור לדף הנחיתה (UTM לפי הכלל, לייחוס בלבד);
  - **Instagram/TikTok:** סרטון 20 שנ׳ "3 מסיבות לסופ״ש בתל אביב", מנתונים שכבר יש. אפשר להפיק אוטומטית רשימה ותמונות (ה-artwork הקיים) ולערוך ידנית;
  - **טלגרם:** ערוץ אוטומטי כבר בנוי בבוט (`bot.channel_id`) אבל לא מוגדר (1.12.2026); אפשר גם ערוץ לכל עיר/ז׳אנר;
  - **שיתוף מהאתר:** ה-Groups ("מי בא?") כבר מייצרים תצוגה מקדימה ל-WhatsApp, שהיא לולאה ויראלית. למדוד אותה.
- **למה:** אלה לא אותות דירוג ישירים, אבל הם מביאים חיפושי מותג, אזכורים ו-`sameAs`, וטראפיק שלא תלוי ב-Google.
- **מאמץ:** M (תפעול שבועי) · **השפעה:** בינונית–גבוהה
- **מדידה:** GA4 לפי source/medium (UTM); עוקבים; חיפושי מותג.

#### L6. ניוזלטר
- **מה:** המייל השבועי (alerts קיים) כמוצר עצמאי: הרשמה בלי חשבון (רק מייל, double opt-in), "הסופ״ש שלך" לפי עיר וז׳אנר, ארכיון ציבורי של גיליונות כדפים ניתנים לאינדוקס (`/newsletter/2026-10-29`).
- **מאמץ:** M · **השפעה:** בינונית (שימור, חיפושי מותג)
- **מדידה:** נרשמים, open/click, חוזרים ב-GA4.

#### L7. שותפויות עם אתרי כרטיסים
- **מה:** פנייה לאתרי הכרטיסים (Go-Out, Eventer, Tixwise, Leaan, Eventim…): פיד רשמי (API/feed) במקום סריקה, ובתמורה תנועה מתויגת, קישור "Listed on SPOTX" ובהמשך שותפים (affiliate, כרגע UTM לייחוס בלבד). פיד רשמי גם פותר את מגבלות החסימה (Chillz, MFW).
- **מאמץ:** L · **השפעה:** בינונית–גבוהה (נתונים טובים יותר, קישורים, הכנסה)

#### L8. אנגלית: קהל תיירים
- **מה:** הגרסה האנגלית היא הזדמנות אמיתית: תיירים ותושבים דוברי אנגלית מחפשים "things to do in Tel Aviv tonight", "Tel Aviv techno parties". כאן Event rich results **כן** יכולים להופיע (משתמשים בארה״ב/בריטניה שמתכננים טיול). צריך: כותרות ותיאורים באנגלית מלאים, ותרגום של שדות האירוע (כותרת, תיאור) כשהם בעברית.
- **למה:** [Managing multilingual sites](https://developers.google.com/search/docs/specialty/international/managing-multi-regional-sites): "translate the content, not only the template". דף באנגלית שכולו טקסט בעברית נחשב כמעט כפילות.
- **מאמץ:** M–L · **השפעה:** בינונית
- **מדידה:** GSC Performance, פילטר Country ≠ Israel ו-`?lang=en`; Enhancements > Events.

---

## מדידה: ציטוטים ב-AI

| ערוץ | איך מודדים |
| --- | --- |
| Google AI Overviews / AI Mode | נכלל ב-GSC Performance > Web ([AI features](https://developers.google.com/search/docs/appearance/ai-features)); אין פילוח נפרד. מעקב ידני: 30 שאילתות קבועות (M3), פעם בשבוע, לרשום אם SPOTX מצוטט |
| Bing Copilot / AI summaries | Bing Webmaster Tools > **AI Performance** (ציטוטים לפי דף ולפי grounding query) |
| ChatGPT | GA4: referral מ-`chatgpt.com` (ChatGPT מוסיף `utm_source=chatgpt.com`); לוגים: בקשות `OAI-SearchBot` ו-`ChatGPT-User` לכל דף |
| Perplexity | GA4 referral `perplexity.ai`; לוגים `PerplexityBot` / `Perplexity-User` |
| Claude | לוגים `Claude-SearchBot` / `Claude-User`; GA4 referral `claude.ai` |
| Gemini | GA4 referral `gemini.google.com` |

- **בניית "AI Visibility panel" פנימי:** סקריפט שבועי שמריץ את 30 השאילתות (עברית ואנגלית) מול ה-API של המנועים שמחזירים מקורות (Perplexity, OpenAI web search, Gemini עם grounding), ושומר האם `spotx.fun` מצוטט ובאיזה URL. כפיצ׳ר, בתיקייה משלו (לפי הכלל), למשל `scripts/ai_visibility/`.
- **ספירת בוטי AI בלוגים** (כבר יש `logs.py`): טבלה יומית לפי user-agent ולפי סוג דף, אחרי אימות IP.
- **GA4:** ערוץ מותאם "AI Assistants" (Channel group) שמאגד את ה-referrers שלמעלה.

---

## KPI

| KPI | מקור | בסיס | יעד 30 יום | יעד 90 יום |
| --- | --- | --- | --- | --- |
| קליקים אורגניים מ-Google (שבועי) | GSC Performance | | +20% | ×2 |
| Impressions לשאילתות לא-מותג | GSC (סינון "spotx/ספוטאקס" החוצה) | | +30% | ×2.5 |
| מספר שאילתות בטופ 10 | GSC | | +25% | ×2 |
| חיפושי מותג (spotx / ספוטאקס / spox) | GSC | | +20% | ×2 |
| Sitelinks בחיפוש "spotx.fun" שמובילים לערים / סוגי אירועים | חיפוש ידני, פעם בשבוע | 0 מתוך 4 (6.12.2026) | 2 מתוך 4 | 4 מתוך 4 |
| מיקום ל-"אירועים", "מסיבות", "לאן יוצאים הערב" | GSC Performance (שאילתות) | | בסיס | טופ 20 |
| אחוז דפי `/e/` מאונדקסים מתוך ה-sitemap | GSC Sitemaps (אחרי Q5) | | +10 נק׳ | ≥70% |
| זמן מפרסום אירוע עד אינדוקס (חציון) | URL Inspection על מדגם של 20 | | ≤3 ימים | ≤24 שעות |
| שגיאות Event ב-Enhancements | GSC | | 0 | 0 |
| Manual actions | GSC | 0 | 0 | 0 |
| 5xx ב-Crawl stats | GSC Host status | | <0.1% | <0.1% |
| CWV "Good" (נייד) | GSC CWV / CrUX | | ≥75% מה-URL-ים | ≥90% |
| ציטוטים ב-Bing Copilot | Bing AI Performance | | בסיס | ×3 |
| ציטוט ב-30 השאילתות הקבועות | סקריפט AI visibility | | בסיס | ≥10 מתוך 30 |
| סשנים מ-AI referrers | GA4 ערוץ AI Assistants | | בסיס | ×3 |
| דומיינים מקשרים (referring domains) | GSC Links | | +10 | +40 |
| click-out ל-`/go/` מתנועה אורגנית | GA4 + `clicks.py` | | +20% | ×2 |
| נרשמים לערוץ WhatsApp / ניוזלטר | WhatsApp / mail | 0 | 500 | 3,000 |

---

## סדר ביצוע מוצע (מה שנשאר)

1. **קודם:** Q7 (Bing Webmaster ומדידה; ב-Search Console: URL Inspection > Request indexing לדף הבית אחרי שינוי 6.12) → Q3 (שאר ה-JSON-LD + ולידציה על כל האירועים) → Q5 (פיצול sitemap) → Q4 (lastmod).
2. **אחר כך:** M3 (מחקר מילים) → M2 (שאר דפי הנחיתה) → M1 (שאר דף האירוע) → M5 / M8 (304, יציבות) → M6 (CWV) → M4 (בלוג) → M7.
3. **מתמשך:** L4 + L5 + L6 במקביל (שיווק) · L1 (מקומות/אמנים) · L2 (GEO) · L3 (ישות) · L7 · L8.

**מה לא לעשות:**
- לא להשקיע ב-FAQPage markup בשביל Google (הוסר ממאי 2026);
- לא להרחיב את llms.txt;
- לא לייצר אלפי דפי צירופים בלי סף ובלי טקסט ייחודי;
- לא לקנות קישורים;
- לא לפתוח Google Business Profile לעסק אונליין;
- לא לצפות לכרטיסי אירוע עשירים בעברית ב-Google.

## מקורות עיקריים
- Event structured data: https://developers.google.com/search/docs/appearance/structured-data/event
- Structured data policies: https://developers.google.com/search/docs/appearance/structured-data/sd-policies
- AI features and your website: https://developers.google.com/search/docs/appearance/ai-features
- Build a sitemap: https://developers.google.com/search/docs/crawling-indexing/sitemaps/build-sitemap
- Crawl budget (large sites): https://developers.google.com/search/docs/crawling-indexing/large-site-managing-crawl-budget
- HTTP status / network errors: https://developers.google.com/search/docs/crawling-indexing/http-network-errors
- Localized versions (hreflang): https://developers.google.com/search/docs/specialty/international/localized-versions
- Helpful content: https://developers.google.com/search/docs/fundamentals/creating-helpful-content
- Spam policies: https://developers.google.com/search/docs/essentials/spam-policies
- Organization / Site names / Sitelinks: https://developers.google.com/search/docs/appearance/structured-data/organization · https://developers.google.com/search/docs/appearance/site-names · https://developers.google.com/search/docs/appearance/sitelinks
- Core Web Vitals: https://developers.google.com/search/docs/appearance/core-web-vitals
- Search Central updates (FAQ deprecation): https://developers.google.com/search/updates
- OpenAI crawlers: https://platform.openai.com/docs/bots · Perplexity: https://docs.perplexity.ai/guides/bots · llms.txt: https://llmstxt.org
- Bing AI Performance report: https://searchengineland.com/bing-webmaster-tools-testing-new-ai-performance-report-468039
