# PartyLinks: רשימת משימות

עודכן: 7.12.2026 (שעון ישראל). ההיסטוריה של הרשימה ב-git (`git log -- docs/PENDING-PUSH.md`).

## ⏳ ממתין לדחיפה

- **Header ברענון: בלי כפתור "שמורים" של אורח למשתמש מחובר** ([SavedLink.tsx](../web/src/saved/SavedLink.tsx), [useMe.ts](../web/src/accounts/useMe.ts), [AccountSlot.tsx](../web/src/accounts/AccountSlot.tsx), [PlanPage.tsx](../web/src/plans/PlanPage.tsx), [architecture.md](architecture.md)): עד ש-`/api/me` ענה, `SavedLink` התייחס למחובר כאורח והציג "שמורים 2", שנעלם אחרי רגע. עכשיו לפי `useSignedInGuess`. אותה תקלה בדף התוכנית (`/plan/:id`): תיבת "התחברו כדי לשמור את הקבוצה" הבהבה למחובר. וגם: עד ש-`/site` ענה, מקום הפעמון והאווטאר לא נשמר (`useMeWaiting`). נבדק מקומית עם נתונים מדומים (Playwright, אפס בקשות לפרוד): מחובר — אין כפתור בשום רגע, הלואדר מחזיק את המקומות, EN לא זז; אורח עם שמורים במכשיר — הכפתור מהציור הראשון. **frontend בלבד.**
- `settings.yaml` / `sources.md`: לוח הזמנים של makore ו-eventer (כבר בתוקף בפרודקשן כגרסת הגדרות 12; הדחיפה רק מסנכרנת את הקובץ).
- **chillz: חיתוך הסריקה מ-~3,371 דפים ל-~1,210 (בעיה #2)** ([sources.md](sources.md#chillz-the-vercel-checkpoint)): `recent_days: 3650 → 120`. chillz משך כל שנה של ה-sitemap (~3,371 דפים × 770KB = ~2.5GB) כדי למצוא 95 אירועים — ~1.9 שנ׳/דף, ~2.1 שעות. מדידה (7.12): כל 95 האירועים החיים עם lastmod עד 59 יום; דגימת 120 מתוך 2,161 הדפים מעל 120 יום = **0 אירועים עתידיים** (62 עבר, 58 דפי מארגן/מקום ריקים). דף שלא עודכן 4 חודשים אין בו אירוע חדש; מארגן שמוסיף אירוע מעדכן את הדף (lastmod עדכני → נשמר). חיתוך ~2/3 מהזמן והתעבורה, **בלי לאבד אף אירוע עתידי**. שינוי הגדרה בלבד, בלי קוד.
- **מכסת-מקבילות לענקים בתור הריצות** ([scheduler.md](scheduler.md), [performance-and-concurrency.md](performance-and-concurrency.md)): `run_priority.max_running_heavy: 2` + `heavy_sources` — לכל היותר 2 מהאגרגטורים הגדולים/הסריקות האיטיות רצים יחד, **חוצה levels**. הבעלים העביר את makore/eventbrite/eventer ל-mid (2.12), ול-mid אין מכסה, אז 5 ענקים תפסו את כל 7 סלוטי ה-mid ו-~95 סריקות חיכו ~6 שעות (7.12). המכסה אורתוגונלית ל-level — הענק שומר על ה-priority שהבעלים בחר, רק לא תופס את הסלוט הכבד האחרון. בדיקה: `tests/test_run_priority.py::test_a_heavy_cap_keeps_a_slot_for_quick_sources_across_levels`. **לא משנה levels של הבעלים.**
- **ריצה שנקטעה רושמת כמה שמרה, לא 0** ([performance-and-concurrency.md](performance-and-concurrency.md), [scheduler.md](scheduler.md)): כל batch כותב את המונה הרץ (found/saved) לשורת `scrape_runs`, אז SIGKILL של דיפלוי לא משאיר ריצת 4.7 שעות על found=0/saved=0 כאילו בוזבזה (ה-batches היו ב-DB כל הזמן; עדכון השורה הסופי נדלג רק כשהתהליך נהרג). זה מה שהטעה אותי בדיאגנוזה. בדיקה: `tests/test_run_progress.py`.
- **posh הועלה ל-`run_priority: mid`** ([scheduler.md](scheduler.md)): גם אחרי ההוצאה מ-heavy, posh נשאר מורעב — 3 סלוטי ה-low (`max_running.low: 3`) הוחזקו ע"י המקורות ה-low האיטיים האחרים (ogo רץ 6+ שעות, eventimlight, ogo_us), ו-posh (seq גבוה) מעולם לא קיבל סלוט (0 אירועים 29.11–8.12). ב-mid הוא מתחרה על 8 הסלוטים בלי מכסת ה-low. **הגדרה בלבד.**
- **מקורות low יצאו מ-`heavy_sources`** ([scheduler.md](scheduler.md)): posh, ogo, ogo_us, eventimlight, shotgun, bonire. הם כבר מוגבלים ב-`max_running.low: 3`, ובהיותם גם heavy הם הורעבו — מתבגרים רק עד mid (לא עוקפים את מאגר ה-mid), ומכסת-הכבדים עקפה אותם בכל פעם ש-2 כבדים רצו. posh לא שמר כלום 29.11–8.12 כך (רץ עד 16 שעות בתור בלי סלוט, f=0). עכשיו רק 14 מקורות mid ברשימת ה-heavy; מכסת ה-low של 3 עדיין מגבילה אותם. **הגדרה בלבד.**
- **eventbuzz: כיבוי חיפוש DuckDuckGo** ([sources.md](sources.md)): `search_pages: 5 → 0`. DuckDuckGo מחזיר 202 בלי תוצאות מפרודקשן (מתועד ב-config מ-23.11) — 5 בקשות מבוזבזות לכל ריצה. Wayback נשאר (עשוי לתפוס אירוע לא-רשום). **הגדרה בלבד.**
- **getin: כיבוי גילוי המארגנים (sitemap + ~53 דפי מארגן)** ([sources.md](sources.md)): `discover_producers: false`. רשת הביטחון לאירועים שה-API מפספס מדדה 0 אירועים נוספים בשתי מדידות (נוב׳ 2026 ו-8.12), אז כבויה — חוסכת sitemap + עד 53 בקשות דף לכל ריצה. אם ה-API יתחיל להשמיט אירועים, מדליקים חזרה. **שינוי הגדרה בלבד, בלי קוד.** השפעה נמוכה על התור: האיטיות של getin היא תחרות על הליבה (GIL), לא הדפים האלה.
- **דף אירוע: מיזוג מוכרים מאותו מלאי + הסתרת "אזל"/"מחיר באתר" כשיש הצעה אמיתית** ([EventPage.tsx](../web/src/pages/EventPage.tsx), [dedup.md](dedup.md)): אירוע אחד הופיע עם ~19 badges סותרים — israelshow/kzattarbut/ticketsi/kupatbravo/tickster הם white-labels של **אותו מלאי kartisim** (אותו seance 214465) והציגו "אזל" ליד "₪66" לאותם כרטיסים, וגם comy/habama/happytlv הציגו "מחיר באתר" (דף המקור בלי מחיר) ליד מוכרים עם מחיר. עכשיו `perSite` ממזג גם לפי מלאי משותף (ה-`id` חולק את ה-source_event_id אחרי ה-`:`), ומסתיר listings של "אזל"/"מחיר באתר" כשקיימת הצעה זמינה-ומתומחרת באירוע. אומת על הנתונים האמיתיים (הקבוצה tickchak:eBjWlovln): badges שהוצגו = 9 מוכרים אמיתיים מתומחרים, kartisim מוזג ל-1, אפס מיזוג שגוי. tsc+eslint+build עברו. **frontend בלבד.**
- **כרטיס ב-₪1 נחשב "חינם"** ([enrichment.py](../src/partylinks/enrichment.py), [config.py](../src/partylinks/config.py), [settings.yaml](../config/settings.yaml), [ui.tsx](../web/src/ui.tsx), [EventPage.tsx](../web/src/pages/EventPage.tsx), [dedup.md](dedup.md)): הבעלים — "אירוע בשקל זה למעשה גם חינם" (דוגמה: [מרתון סטנד אפ, מ-₪1](https://spotx.fun/e/45kt5hxs)). חדש `enrichment.free_price_max: 1` (ברירת מחדל 0 = ללא שינוי): טיר במחיר `0 < price ≤ הסף` מסומן `is_free`, כך שהאירוע נספר כ"כניסה חופשית" — מופיע בפילטר "בחינם" (`group_has_free_entry`) ומתויג "חינם", **והמחיר האמיתי נשאר** על הטיר (כפתור הרכישה ושורות המוכרים עדיין מציגים ₪1). אירוע ללא טירים מכוסה דרך `min_price ≤ הסף` ב-`_entry_type`; pay-at-door לעולם לא הופך לחינם. frontend: הפילטר free_and_paid מדלג על טירי `is_free`, כך ש"חינם · החל מ-₪49" לעולם לא קורס ל"חינם · החל מ-₪1"; תג האירוע עבר ל-`group_entry_type` (עקבי עם המחיר, זהה לאירוע יחיד). אומת: 5 בדיקות חדשות ב-[test_enrichment.py](../tests/test_enrichment.py) (14 עברו), tsc+eslint+vite build, וסימולציית priceLabel על צורות הנתונים של הדוגמה. **הערה:** בסריקה הראשונה אחרי הדיפלוי אירועי ₪1 קיימים יעברו false→true על `has_free_entry` → אירוע "free_entry_started" ל-watchers של אותם אירועים (חד-פעמי).
- **airportsdata עודכן 20260902 → 20261207** ([pyproject.toml](../pyproject.toml), [requirements.txt](../requirements.txt)): snapshot הנתונים האחרון של מיפוי קוד שדה-תעופה → עיר/מדינה/אזור-זמן (abroad.py ו-issta/megaevents/partiq/tickethouse). אומת מול PyPI (אכן האחרון) והתקנה מקומית: 7,964 שדות תעופה, TLV→תל אביב/IL/Asia/Jerusalem. **עדכון תלות בלבד.**
- **artwork: שאילתת "חסר תמונה" רצה סריאלית, לא מקבילית** ([artwork.md](artwork.md)): מעבר ה-artwork נכשל ב-`statement timeout` (00:21, 9.12). מדידה ב-EXPLAIN ANALYZE בפרוד: ה-anti-join (`NOT EXISTS` על group_id, 370k שורות) בתוכנית מקבילית בונה hash ב-shared memory דינמי (`/dev/shm` קטן בקונטיינר ה-Postgres) ונפל על `DiskFull: No space left on device`, ותחת עומס חרג מ-120 שנ׳. סריאלי (`SET LOCAL max_parallel_workers_per_gather = 0`) הוא נשפך ל-temp בדיסק (ללא הגבלה) ורץ ב-**1.6 שנ׳**. תחום לטרנזקציה של `needing()` בלבד. בדיקות: `tests/test_artwork.py` (9/9). **שינוי קוד בלבד.**
- **WARNING יוצא ל-stdout, רק ERROR+ ל-stderr** ([logs.py](../src/partylinks/logs.py)): Railway צובע כל שורה ב-stderr כ-"error" אדום. אזהרות שגרתיות — throttle של pace, המתנה לסלוט בתור, חסימת מקור (`SourceBlockedError` → `log.warning`) — נראו כשגיאות. עכשיו handler ה-stdout מסנן `_Below(ERROR)` (כולל INFO ו-WARNING) ו-stderr מוגדר `ERROR`. נקודת הניתוב היחידה; אין קוד אחר שכותב ל-stderr. **שינוי קוד בלבד, ללא שינוי התנהגות פונקציונלי.**
- **ספירת דפי הנחיתה נעשית ב-DB, על העותק המוצג בלבד** ([performance-and-concurrency.md](performance-and-concurrency.md)): `genre_counts` ו-`city_genre_counts` משכו ~160 אלף שורות לפייתון כל קריאה וספרו שם (4.13 שנ׳, העסקה פתוחה לשניות). עכשיו `GROUP BY` ב-DB + `is_primary` + הרחבת ז'אנרי-אב פעם לכל צירוף (0.31 שנ׳, תוצאה זהה). הספירה תואמת לרשימה שהדף מציג, אז דף דק כבר לא נשען על עותק כפול נסתר. **שינוי נראה:** 3 דפי ז'אנר נופלים (deep_house, indie_dance, organic_house) — חצו את הסף של 3 רק בזכות כפילויות. בדיקות: `tests/test_landing_counts.py`.

## ✅ בפרודקשן ב-7.12.2026

- **makore ו-eventer רצים פעם בלילה** (גרסת הגדרות 12, בלי דיפלוי; `settings.yaml` ו-[sources.md](sources.md) מסונכרנים): 8 המקומות היו בשימוש 95%, ו-136 סריקות חיכו עד 7 שעות. makore ב-21:41, eventer ב-02:56; eventbrite כבר פעם בלילה (01:43).
- **(`e138c209`) גולש מחכה למקום בנייה ולא מקבל 503**, **(`fc829038`) HappyTLV: הופעה שהתקיימה לא נספרת ככשל**: נדחפו ב-12:00, נבדקו בפרודקשן.

## ✅ נדחף ב-6.12.2026

- **(`272b34fb`) SEO של דף הבית: שאילתות כלליות, sitelinks לערים ולסוגי אירועים, שם האתר בעברית ובאנגלית** ([seo-and-blog.md](seo-and-blog.md#home-page-search-intent-site-name-and-sitelinks), [seo-geo-aeo-plan.md](seo-geo-aeo-plan.md)): כותרת "אירועים ומסיבות בישראל: לאן יוצאים הערב? · SPOTX" ותיאור חדש (SSR, index.html ו-Home.tsx זהים); תפריט ה-SSR נפתח בהערב, סופ״ש, מסיבות, הופעות, סטנדאפ, תיאטרון, ילדים ו-5 ערים (כולם 200 בפרודקשן, 6.12); `alternateName`: ספוטאקס, ספוט אקס, Spot X, ספוקס, SPOX, spotx.fun (`site.alternate_names`). נבדק בפרודקשן אחרי הדיפלוי: הכותרת וה-alternateName החדשים.
- **תמונה חלופית לכותרת עם אימוג'י חדש** ([artwork.md](artwork.md)): python-bidi נפל על U+1FADF (לא מוכר ב-Unicode של השרת) ואירוע ogo נשאר בלי תמונה; התו מושמט מהציור.
- **Posh: אירוע בלי שם לא נספר ככשל** ([sources.md](sources.md)): מארגן פרסם תאריכים של bar crawl עם שם ריק (גם ב-Posh עצמו אין שם); הם לא נכנסים לאתר ולא נרשמים כ-ParseError.
- **מטמון מזג האוויר נשמר גם כשהאתר והעובד שומרים יחד** ([performance-and-concurrency.md](performance-and-concurrency.md)): קובץ זמני לכל תהליך ונעילה בין ה-threads של תור הריצות; ב-18:20 וב-20:40 שמירות נכשלו ב-ENOENT.
- **ממומן שהוסר נעלם מיד** (`a6c59591`, [api.md](api.md)): `/events/sponsored` עם `Cache-Control: no-cache`; הדפדפן שמר את הפס עד 90 שנ׳.
- **קישורים של מקורות אחרים נטענים רק לסורק שמשתמש בהם** (`reads_linked_urls`, [scanners.md](scanners.md)): כל ריצה קראה 180 אלף קישורים מכל טבלת האירועים; happytlv נכשל ב-20:12 על statement timeout כשהתור היה מלא. עכשיו רק 12 הסורקים שקוראים אותם.
- **סרטון פרומו חדש** (`social/video/SPOTX_2026_promo_*.mp4`, 9x16 / 4x5 / 1x1, ~33 שנ׳, פסקול חדש 128 BPM): מקור ב-`social/video/src/video4.html`, פירוט ב-[social/README.md](../social/README.md). לא נכנס לאימג' של Docker.
- **כפילות: כותרת בעברית מול אנגלית** ([dedup.md](dedup.md)): מצעד הגאווה 2027 הופיע פעמיים (אפליקציית Secret Tel Aviv בעברית עם `title_en`, secrettelaviv.com באנגלית). רשומה עם `extra.title_en` נבדקת גם לפי הכותרת האנגלית.

## ✅ נדחף ב-5.12.2026

- **airdrop ישירות, בלי פרוקסי** (`f61fd7a8`): מכתובות evomi האתר החזיר דף של 12KB בלי אף אירוע; ישירות מ-Railway 333 כרטיסים.

ב-06:21 (`b4441907`):

תיקוני ביקורת אבטחה (5.12.2026, skill security-audit של Cloudflare, פרופיל quick).

- **תמונות: אין גישה לרשת הפנימית** (`87374c05`, [artwork.md](artwork.md)): כתובת תמונה מאתר מקור (או הפניה ממנה) לא מגיעה ל-loopback / רשת פרטית / `*.railway.internal`.
- **IP מכותרת לא הופך בקשה ל"מקומית"** (`5915757e`, [deployment.md](deployment.md)): `127.0.0.1` / `localhost` ב-X-Real-IP או CF-Connecting-IP דילגו על חסימות והגבלות קצב.
- **פייסבוק לא נשאר על חשבון שהופך לאדמין** (`b7bb5262`, [accounts.md](accounts.md)): שורה שפייסבוק יצר לפי כתובת האדמין, ואז גוגל הפך לאדמין; עכשיו פייסבוק מנותק וכל הסשנים הקודמים נגמרים.
- **טוקן אדמין ריק = אין טוקן** (`19af64fb`, [admin.md](admin.md)).
- **קישורי `javascript:` / `data:`** (`0413b665`, [ticket-links.md](ticket-links.md)): `outbound()` ודף המקום מעבירים רק http(s) (עד עכשיו רק ה-CSP עצר).
- **בדיקת SQL injection** (התחברות, חיפוש, כל נתיבי האדמין): אין injection. תוקנו: `%` / `_` בסינון ז'אנר ובחיפוש האדמין הם אותיות ולא תווים כלליים, חיפוש מתאים עד 8 מילים (`f26792df`, [search.md](search.md)); סוד פייסבוק ריק לא מאמת `signed_request` (`0910ee44`).

## ✅ נדחף ב-4.12.2026

- **חיפוש תקוע על 96%, השורש** (`febccdbb`): אינדקס השמות נבנה ב-Python כ-6 שניות כל 10 דקות ובחיפוש הראשון אחרי כל דיפלוי, וכל בקשות התהליך חיכו; ההשלמה האוטומטית סרקה 70 אלף שמות בכל הקשה (~120 מ"ש). עכשיו: אינדקס מערכים ייחודיים מה-DB (~1.7 שניות, בעלייה ופעם בשעה), השלמה 17-57 מ"ש. נמדד בייצור: חיפוש קר 0.12-0.35 שניות.
- **בוט חיפוש לא מחכה 8 שניות** (`001a91e9`): OAI-SearchBot חיכה לבנייה ב-API וקיבל 503.
- **כותרת ריקה** (`f03a968a`): כותרת בלי אות/ספרה מקבלת שם מהליינאפ / המארגן / שורת התיאור (GO-OUT Justhat, dice "@", posh "!").
- **כפילויות: אות חסרה בשם** (`d432f956`): "MIKI" מול "OMIKI" לצד מילה ארוכה זהה; OMIKI CROSSOVER קבוצה אחת בייצור.
- **חיפוש תקוע על 96%**: בוטים מקבלים JSON רק מהמטמון, ושני תהליכי web (`api.web_processes: 2`); חיפוש באנגלית של `extra.title_en` (אינדקס recipe 2); `&amp;` בכותרות; לוג יומי בלבד; HOT Cinema ישירות בלי הפרוקסי.
- **ליינאפ** (`2ede7473`): מילה באנגלית באותיות גדולות (CROSSOVER) לא מפורקת לשמות אמנים ("CROS · SOVER").
- **כפילויות: ערב מועדון** (`6465cf79`, [dedup.md](dedup.md)): דלתות ושעת המסיבה (עד 150 דקות), אולם בכתיב אחר, עברית מול לטינית; OMIKI CROSSOVER ברידינג 3 (25 רשומות, 6 קבוצות) הופך לקבוצה אחת. לבדוק על יום שלם בפרודקשן.
- **גרסה אחת מהציור הראשון** ([architecture.md](architecture.md)): הלואדר הקטן במקום טקסט זמני או שורה שמתמלאת אחר כך: כותרת עליונה (מחובר/לא), שורות וצ׳יפים בדף הבית, החידון, חנויות, מפה, דף עיר, חו״ל, מקום ואמן (`/landing-info` מביא לוגו, קישורים ופרופיל אמן), דף אירוע (תחזית, קופונים, פרטי המקום, תכנון הערב), בלוג (`shown` ב-`GET /posts/{slug}`: השרת והאתר באותו deploy), "בלי X" כשאין תוצאות. תשובה ריקה שומרת את המקום עם שורה שאומרת זאת.
- **לבבות שמורים** מהציור הראשון (עותק מקומי לפי חשבון) ותיקון ביטול שמירה מהעותק.
- **מזג אוויר**: בלי `weather.max_days`, כל משבצת של MET מוצגת (~9.5 ימים).
- **פוסטר בדף אירוע** בריבוע קבוע בדסקטופ; טעינה מוקדמת של הפונטים Heebo 400 ו-Rubik 700.
- **~20 תיקוני טקסט בסורקים**: קוראים את גוף הדף ולא רק את ה-JSON-LD הקטוע ([sources.md](sources.md)): happytlv (וה-FAQ בדף המקום), airdrop, megatickets, תיאטרון באר שבע, אקרופוליס החדשה, ניקו ניטאי, drop, ogo בחו״ל (טווח מחיר), eventati, parties247 (גיל), fever (עברית), תרבות נס ציונה, glatticket, Ticket Tailor, inperson, קול סדנה, stayhappening/happeningnext, tiktik, יוצאים. הגדרות חדשות: `title_genres_only`, `genre_text_chars`, תוספות ל-`text_ignore`.
- **Fever: כותרת בעברית** (`8318577c`, החלטת הבעלים 4.12), האנגלית נשמרת ב-`extra.title_en`; כתובת `/event/<slug>` ישנה עוברת 301 לפי ה-hash (`f73042a5`). **ogo.co.il ו-ogo בחו״ל: טווח מחיר** (`030e7db2`): 6 מתוך 39 אירועים קיבלו מחיר מינימום נכון (למשל 65 ← 45-65). התיקון הקודם ל-ogo בחו״ל נדרס בעיבוד ולא עבד.
- **כפילויות שלבים 1-2**: סט הערכה (301 זוגות מתויגים, `tests/fixtures/dedup_eval/`) וטביעת פוסטר (`event_images.poster_hash`, עמודה חדשה; ה-backfill `poster-hashes` לא הורץ בפרודקשן).
- **settings.yaml**: המפתח `nightclubs` הופיע פעמיים ב-`declared_genres` (`52bb362d`).

## 🔍 לבדוק אחרי הריצות הראשונות בפרודקשן (3.12.2026)

- **Posh**: הריצה הראשונה ברוטציה (03:17): עד 25,000 דפים חדשים, ואחר כך כ-10,000 לריצה.
- **בת שבע** (מקור חדש): audit פרודקשן (`audit_sources.py --db --json`), `audit_free_prices.py`, ו-6 השורות בהרצליה / רחובות / מגידו שקיבלו נקודה במפה.
- **בית ברל**: אחרי תיקון ה-sitemap (`4c0567eb`) הריצה אמורה למצוא אירועים (לפני: 0).
- **ראשון לציון** (`sharepointmuni` דרך הפרוקסי הישראלי בתשלום): 28 אירועים; לבדוק שהריצות הבאות מצליחות.
- **Funzing**: ה"כרטיסייה: 4 שיעורים" (146 מועדים) ירדה מהאתר.
- **Lev, HOT, HappyTLV**: יותר בקשות לריצה; HappyTLV בלי כשלי "כבר לא בלוח".
- **תור הריצות**: עומס (72% ב-2.12 בצהריים).
- **חגים**: דפי החגים החדשים, התמונות, וימי האבל (7.10, עולי אתיופיה) בלי שום קידום.

## 🔴 פתוח

- **סרטון שותפים** ב-/partners: ממתין לקישור YouTube מהבעלים (הטמעה בלחיצה).
- **מדיניות הפרטיות** (פירוט ב-[legal.md](legal.md)): לא מזכירה passkeys, וטבלת האחסון ב-`consent.tsx` חסרה מפתחות שהאתר כותב.
- **עיר מתוך הפין** לאירועים בלי עיר: יישובים מעבר לקו הירוק נוספו (`area_towns`), יישובים פלסטיניים מוסתרים (`BEYOND_AREA`); לבדוק כמה אירועים נשארו בלי עיר.
- **מקום לשורות ממומנות** (#11): להחלטה.
- **תיאורי bonire**: קריאת דף לכל אירוע עולה ~2,700 בקשות לריצה; להחלטה אם שווה.
- **getin**: לבדוק את ה-API שלהם.
- **מתגי הכפילויות** (שלבים הבאים בתוכנית): רק אחרי מספרים של יום שלם.
- **shotgun**: חסום ב-checkpoint לבוטים; לא נבדק.

## ⏸ ממתין לאירוע חיצוני

- **מוזיאון האופנה תל אביב** (עזריאלי שרונה): עוד לא נפתח (צפי: תחילת 2027). לבדוק שוב כשייפתח (WordPress, wp-json).
- **"חדשנות על הבר"** (רשות החדשנות): עונת 2026 נגמרה ב-10.11. לבנות כשתפורסם עונת 2027.

## הוחלט (2.12.2026)

- **Funzing**: בלי קורסים ("קורס", "כרטיסייה", "שיעורים" בכותרת); שיעור בודד נשאר.
- **שעה של אירועים בחו״ל**: שעון ישראל בכל מקום, עם בלון "🇮🇱 שעון ישראל" ([cities.md](cities.md)).
- **חוות בוטים**: נשארות, בלי חסימה.
- **תוכנית ההתאמה האישית** ([home-personalization.md](home-personalization.md)): לא עכשיו.
- **ימי זיכרון ואבל** (יום השואה, יום הזיכרון, ט׳ באב, יום כיפור, 7.10 וכ״ד בתשרי, יום רבין, עולי אתיופיה): לעולם לא מקודמים כימי מסיבות, בשום משטח ([architecture.md](architecture.md), [bot.md](bot.md)).
- **סדר השורות בדף הבית**: משתנה בכל טעינה, הראש קבוע ([home-page.md](home-page.md)).
- **Parks**: קורא 10 חודשים קדימה. **כשרי תעופה**: בלי חבילות ספורט בחו״ל.

## להחלטה של הבעלים

- **פילטר גיל** ([age-filter-design.md](age-filter-design.md)): אישור הסיכום.

## בדיקה לפני כל push

```bash
python -c "import yaml; yaml.safe_load(open('config/settings.yaml', encoding='utf-8'))"
```
