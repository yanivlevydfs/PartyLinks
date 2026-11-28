# דף הבית: מקטעים, הקשר והתאמה אישית: מסמך תכנון

> סטטוס: **תכנון, ממתין לאישור הבעלים**. נכתב 28.11.2026. אף שורת קוד עוד לא נכתבה.
> כל שעה במסמך היא שעון ישראל. שמות קבצים ומזהים באנגלית.

---

## 1. הבעיה והמטרה

**הבעיה.** בדף הבית יש היום כ-116 שורות: 106 מ-`home_rails.rows`, 9 שורות חכמות (`smart_rails`) ושורת החג הקרוב. הן מוצגות ברשימה שטוחה אחת, לפי הסדר ב-YAML. מבקר שגולל מאבד כיוון, ולא מגיע למה שמעניין אותו.

**המטרה.** מבקר מוצא תוך שניות את מה שמתאים לו:
1. **מבנה:** מקטעים עם שמות, סרגל קפיצה, ו"עוד" במקום גלילה אינסופית.
2. **הקשר:** מה שרלוונטי עכשיו עולה ראשון: שעה, יום, חג קרוב ואזור.
3. **אישי:** מה שהמבקר אוהב עולה ראשון, בלי הרשמה. מי שנרשם שומר את זה בחשבון ובונה לעצמו לוחות.

**לא בתוכנית:**
- תשובת `/events/rails` נפרדת לכל משתמש. המטמון נשאר משותף.
- מודל המלצות בשרת.
- פרסום מותאם.
- איסוף נתונים אישיים בשרת למבקר שלא נרשם.

### מדדי הצלחה
| מדד | איך נמדד | יעד ראשוני |
|---|---|---|
| שיעור לחיצה כולל בדף הבית (CTR) | לחיצות כרטיס חלקי שורות שנצפו (`rail_stats`) | עלייה מול נתוני הבסיס שנאספים לפני שלב 1 |
| עומק גלישה | כמה מקטעים שונים נצפו בביקור | לפחות 3 |
| שימוש בסרגל הקפיצה | לחיצות על כפתורי הסרגל חלקי ביקורים | נמדד ומוצג, אין יעד |
| שורות מתות | שורות עם 0 לחיצות ב-14 יום | מסומנות ב-admin להחלטה |
| יציבות | שגיאות JS בדף הבית, ו-503 על `/events/rails` | 0 חדשות |

---

## 2. מה קיים היום (בסיס לבנייה, לא לשכפול)

| נושא | איפה | הערה |
|---|---|---|
| הגדרת שורות | `home_rails/config.py` `HomeRail` :18-66, `HomeRailsSettings` :69-90, yaml :174-333 | אין שדה מקטע |
| בניית השורות | `api.py` `/events/rails` :1984-2107, `RowCache` `home_rails/__init__.py:23-69` | כ-0.5 שנ' לשורה. 81 שורות בבת אחת לקחו 42 שנ' |
| מטמון | `ResponseCache` לפי `(path, query)`, משותף לכולם | אסור להוסיף פרמטר אישי ל-`/events/rails` |
| העתק בדפדפן | `useRails` → `useKept("rails2")` ב-`q:rails2` (כ-2.7MB) | מגבלת localStorage היא כ-5MB |
| ציור | `Home.tsx` `Trending` :206, `LazyRow` :227, `Rail` :244 | 6 שורות מצוירות מיד, השאר כשמתקרבים אליהן |
| כותרות | `i18n.ts` `t.rails` (he :139, en :491) | מפתח בלי כותרת לא מוצג |
| חשבון | `accounts/*`, `useMe.ts`, `/api/me` | `SameOrigin` + `limited` לכתיבות |
| סנכרון מקומי לחשבון | `saved/useSaved.ts` (zustand persist + `/merge`) | **התבנית להעתקה** |
| מסננים שמורים | `alerts/criteria.py` `Criteria` | ישמשו את הלוחות האישיים |
| שאלון | `pages/Quiz.tsx` (5 שלבים, `GenrePicker`) | התשובות לא נשמרות היום |
| לחיצות | טבלת `clicks` דרך `/go/{id}` | כרטיס בדף הבית הוא `<Link>`, ו**מפתח השורה לא נרשם בשום מקום** |
| צפיות | `event_views` דרך `record_later` | תבנית הכתיבה ברקע, מאז אירוע ה-pool של 24.11 |
| הסכמה ופרטיות | `consent.tsx` `STORAGE` :119-185 (זו גם הטבלה ב-/privacy), `Privacy.tsx` | כל מפתח localStorage חדש חייב להופיע שם |
| מחיקת חשבון | `accounts/service.py:77-85` מסתמך על `ON DELETE CASCADE` | כל טבלת משתמש חייבת FK עם CASCADE |
| מיגרציות | `create_schema` מוסיף טבלאות ועמודות בלבד | אין Alembic. עמודה חדשה: nullable או ערך ברירת מחדל קבוע |

---

## 3. עקרונות (לא עוברים עליהם)

1. **מטמון משותף:** `/events/rails` זהה לכל מבקר. השרת שולח `layout` קבוע אחד, וכל הסידור האישי קורה בדפדפן בפונקציה טהורה אחת, `arrange()`.
2. **בלי ערכים בקוד:** מקטעים, שיבוצים, סדר, ספי "עוד", כללי הקשר, אפשרויות השאלון ותקרות הפרופיל נמצאים כולם ב-`config/settings.yaml`, וניתנים לעריכה ב-admin.
3. **עברית:** כל טקסט שמוצג למשתמש בעברית, ובאנגלית דרך i18n. שמות ערים ואזורים כפי שהם, בלי שום שינוי.
4. **פרטיות:**
   - למבקר בלי חשבון שום דבר אישי לא יוצא מהדפדפן.
   - הספירה בשרת אנונימית, מצטברת לשורה וליום.
   - לחיצות פסיביות ישפיעו על הסדר רק בהסכמה מפורשת (ראו §10).
5. **שקט למשתמש:** הסדר נקבע פעם אחת בטעינה. שום שורה לא זזה מתחת לאצבע.
6. **עמידות:** אם localStorage חסום, מלא או מכיל נתון פגום, הדף נטען רגיל, בלי התאמה אישית.
7. **שלבים קטנים:** כל שלב נדחף לבד, נבדק לבד, ויש לו מתג כיבוי ב-config. ביטול בלי deploy.
8. **ביצועים:** מה שמאחורי "עוד" לא מצויר ב-DOM. `LazyRow` נשאר. הפרופיל שוקל עד 4KB. `layout` שוקל עד כ-4KB.

---

## 4. ארכיטקטורה

```
config/settings.yaml (home_layout:)
        │
        ▼
HomeLayoutSettings ──► LayoutOut (≈3KB) ──► /events/rails (compact) ── shared cache ──► q:rails2
                                                                                        │
          context.ts (time, day, holiday, region) ──────────────────────────────────────┤
          profile.ts (spotx-home in localStorage / /api/me/home-profile) ───────────────┤
                                                                                        ▼
                                                     arrange(railKeys, layout, ctx, profile)
                                                                                        │
                                                           SectionedRails ─► JumpBar / Section / Rail
```

### 4.1 Config: `src/partylinks/home_layout/config.py`

```python
class LayoutSection(BaseModel):
    key: str                      # unique; title: t.sections[key] (or he/en below)
    rows: list[str]               # row keys in "strongest first" order
    show: int | None = None       # rows before "more" (None: show_default)
    icon: str = ""                # jump-bar icon
    he: str | None = None         # optional title override (see decision D2)
    en: str | None = None

class ContextRule(BaseModel):
    key: str
    days: list[str] = []          # monday..sunday, empty = every day
    from_hour: int                # 0-23, Israel time
    to_hour: int                  # 0-24; from > to wraps past midnight
    sections: list[str] = []      # moved up, in this order
    rows: list[str] = []          # moved to the top of their section

class ProfileLimits(BaseModel):
    max_hidden: int = 40
    max_pinned: int = 12
    max_counts: int = 60          # row + genre counters kept
    max_bytes: int = 4096
    click_weight: float = 1.0
    quiz_weight: float = 3.0
    learn_default: bool = False   # passive click learning off until opted in

class QuizOption(BaseModel):
    key: str; icon: str
    genres: list[str] = []        # genre families it means
    sections: list[str] = []      # sections it moves up

class HomeLayoutSettings(BaseModel):
    enabled: bool = False         # rollback switch: off = today's flat list
    sections: list[LayoutSection] = []
    default_section: str = "more" # unplaced rows (new smart rows, admin-added rows)
    show_default: int = 4
    holiday_first: bool = True
    region_section: str = "regions"
    region_rows: dict[str, str] = {}      # region key -> row key
    context: list[ContextRule] = []
    profile: ProfileLimits = ProfileLimits()
    personal: bool = False        # phase 3 switch
    stats: bool = False           # phase 4 switch
    taste_quiz: list[QuizOption] = []
```

**הבדיקות של המודל:**
- מקטע כפול, או שורה ששובצה בשני מקטעים: **שגיאה**.
- מפתח שורה שלא קיים: **אזהרה בלבד**, כי admin שמוחק שורה לא אמור להיחסם, וטסטים מחליפים את `home_rails.rows`.
- `default_section` שלא קיים ב-`sections`: שגיאה.
- כלל הקשר עם שעה לא חוקית: שגיאה.
- כלל הקשר שמפנה למקטע לא קיים: שגיאה.

### 4.2 השרת
- `RailsOut` ו-`RailsCompactOut` מקבלים שדה חדש: `layout: LayoutOut | None`.
  - הוא נבנה מה-config, אחד לכולם.
  - כשהוא כבוי, `None`, והאתר מציג את הרשימה השטוחה של היום.
  - כיוון שהוא נשמר יחד עם `q:rails2`, הוא תמיד מתאים לשורות שבאותו עותק.
- `POST /events/rails/hits` (שלב 4): מונים אנונימיים.
- `/api/me/home-profile` (שלב 5) ו-`/api/me/dashboards` (שלב 6): כולם `private, no-store`, `SameOrigin` ו-`limited`.

### 4.3 הדפדפן: תיקייה חדשה `web/src/home_layout/`
| קובץ | אחריות |
|---|---|
| `arrange.ts` | **פונקציה טהורה אחת** לכל הסידור: מקבלת מפתחות שורות, layout, הקשר ופרופיל, ומחזירה `Section[]` (`{key, shown[], more[], hiddenCount}`) |
| `context.ts` | שעה, יום ותאריך בשעון ישראל, החג הקרוב (`rails.holiday`), ואזור (רק אם הרשאת מיקום כבר ניתנה) |
| `profile.ts` | store של zustand עם persist ‏`spotx-home`. האחסון עטוף ב-try/catch, ואם הוא נכשל עוברים לזיכרון בלבד. כולל `migrate()`, קיצוץ לתקרות, ופעולות hide / pin / count / quiz |
| `SectionedRails.tsx` | מחליף את גוף `Trending` בדף הבית. `Trending({rows})` השטוח נשאר לתוצאות של חיפוש ריק |
| `JumpBar.tsx` | שורת כפתורים דביקה, אחד לכל מקטע לא ריק, עם `scrollIntoView` ומקטע פעיל לפי `IntersectionObserver` |
| `RowMenu.tsx` | תפריט "⋯" בראש כל שורה: נעץ, הסתר, הוסף ללוח (בשלב 6) |
| `RowFinder.tsx` | "מצא שורה": חיפוש בכותרות השורות והמקטעים, שפותח את המקטע וגולל לשורה |
| `TasteCard.tsx` | כרטיס "מה בא לך?" של 3 לחיצות, פעם אחת, ואפשר לדלג |
| `hits.ts` | איסוף צפיות ולחיצות לשורה ושליחה ב-`sendBeacon` אחד ב-`pagehide` (שלב 4) |

---

## 5. מפת המקטעים המוצעת (כל 116 השורות)

הכלל: כל שורה במקטע אחד בלבד. סדר השורות בתוך מקטע: החזקות קודם. מה שלא שובץ הולך ל-`more` ("עוד דברים"), וטסט מוודא שאין שורה שנעלמת.

| # | מקטע (key) | כותרת | מוצג לפני "עוד" | שורות (לפי הסדר) |
|---|---|---|---|---|
| 1 | `hot` | 🔥 חם עכשיו | 3 | trending, popular, most_saved, new_today, last_tickets, price_down |
| 2 | `tonight` | 🌙 הערב והלילה | 4 | tonight, now, starting_soon, parties_tonight, live_tonight, bars_tonight, clubs_tonight, latest_tonight, free_now, after_hours, weather |
| 3 | `weekend` | 🎉 הסופ״ש | 4 | weekend, thursday_night, parties_weekend, live_weekend, friday_noon, weekend_morning, kids_weekend |
| 4 | `holidays` | 🎄 חגים ועונות | 4 | holiday, christmas_markets, christmas, hanukkah_kids, new_year, purim, ramadan, pride_month |
| 5 | `parties` | 🪩 מסיבות ומועדונים | 4 | big_parties, clubs, electronic, techno, house, trance, afro_house, hiphop, mainstream, latin, disco, dark_wave, free_parties, cheap_parties, age21, adult_parties |
| 6 | `live` | 🎤 הופעות ומוזיקה | 4 | live, israeli, rock, mediterranean, jazz, classical, singalong, world, jewish_music, metal, chill, live_free, live_cheap, festival, abroad_fest |
| 7 | `stage` | 🎭 במה ומסך | 3 | standup, theatre, musicals, cinema, circus, drag |
| 8 | `out` | 🍸 יוצאים לבלות | 4 | happy_hour, date_night, date_spots, friends, open_bar, karaoke, quiz, top_rated, unusual, splurge, dog_friendly, salsa, singles, meetups |
| 9 | `food` | 🍽️ אוכל וקולינריה | 3 | food, fine_dining, coffee_carts |
| 10 | `family` | 👨‍👩‍👧 משפחה וילדים | 3 | kids, kid_friendly_places, escape |
| 11 | `culture` | 🖼️ תרבות והעשרה | 4 | exhibitions, museums, lectures, workshops, tours, markets, hitech |
| 12 | `body` | 🏃 ספורט וגוף | 3 | sports, active_sport, wellness |
| 13 | `regions` | 📍 לפי אזור | 5 | jerusalem, north, south, sharon, gush_dan |
| 14 | `deals` | 💸 בזול ובחינם | 3 | deals, cheap, free |
| 15 | `communities` | 👥 קהילות | 4 | lgbt, students, over40, youth, seniors, women, english, russian, volunteering |
| – | `more` | ✨ עוד דברים | 4 | כל שורה שלא שובצה |

**הערות:**
- 16 מקטעים הם עדיין הרבה. סרגל הקפיצה גולל אופקית, ומקטע ריק לא מקבל כפתור.
- **סדר המקטעים** הוא הסדר בטבלה כברירת מחדל, וכללי ההקשר משנים אותו (§6). המיפוי כולו נמצא ב-config, וה-admin משנה אותו בלי deploy.
- `latest_tonight` ו-`bars_tonight` נמצאים בלילה ולא ב"יוצאים", כי הערך שלהם הוא "עכשיו".

---

## 6. סדר לפי הקשר (שלב 2): הכללים המוצעים

| כלל (key) | ימים | שעות | מקטעים שעולים | שורות שעולות לראש המקטע |
|---|---|---|---|---|
| `late_night` | כל יום | 21-04 | tonight, parties, out | latest_tonight, after_hours, clubs_tonight |
| `evening` | כל יום | 17-21 | tonight, live, out | tonight, live_tonight, happy_hour |
| `thursday` | חמישי | 12-24 | weekend, parties | thursday_night |
| `friday_morning` | שישי | 07-14 | weekend, food, family | friday_noon, weekend_morning, kids_weekend |
| `saturday_day` | שבת | 08-18 | family, culture, weekend | weekend_morning, kids_weekend, tours |
| `weekday_day` | א'-ה' | 08-17 | culture, family | lectures, workshops |

**חג:** כש-`rails.holiday` קיים, או כשיש שורת חג לא ריקה, המקטע `holidays` עולה ראשון, אחרי `hot`.

**אזור:** האזור נקבע רק אם `navigator.permissions.query({name:"geolocation"})` מחזיר `granted`. הדף לעולם לא מבקש הרשאה בעצמו. כשיש אזור, `regions` עולה, ושורת האזור (לפי `region_rows`) מגיעה ראשונה. אם תוצאת המיקום מגיעה באיחור, היא מוחלת רק בתוך המקטע `regions` (אם הוא עוד לא על המסך), או בביקור הבא.

**סדר העדיפויות בין כללים:** נעיצות של המשתמש, אחריהן חג, אחריהן כלל השעה, אחריו האזור, ובסוף סדר ברירת המחדל. מקטע `hot` נשאר תמיד ראשון, אלא אם המשתמש הסתיר את שורותיו.

---

## 7. התאמה אישית בלי חשבון (שלב 3)

### 7.1 הפרופיל (`spotx-home` ב-localStorage, עד 4KB)
```ts
interface HomeProfile {
  v: 1;                         // schema version (migrate() upgrades; corrupt -> fresh)
  updated: number;              // ms
  hidden: string[];             // row keys, ≤ max_hidden
  pinned: string[];             // row keys, ≤ max_pinned, user order
  quiz?: { options: string[]; at: number };      // TasteCard / Quiz answers
  rows: Record<string, number>; // clicks per row   (only when learn = true)
  genres: Record<string, number>; // clicks per genre family (only when learn = true)
  learn: boolean;               // passive learning opt-in (D1)
  tasteSeen: boolean;
}
```
- **קיצוץ:** כשעוברים את התקרה, הספירות הנמוכות נחתכות קודם. אם עדיין חורגים, ההסתרות הישנות נחתכות.
- **מפתח שורה שכבר לא קיים:** נשמר ולא משפיע. נמחק בקיצוץ הבא.
- **כתיבה:** מושהית ב-500ms ועטופה ב-try/catch. אם היא נכשלת, הפרופיל עובר לזיכרון בלבד לאותו ביקור.

### 7.2 נוסחת הדירוג (בתוך `arrange`)
לכל שורה: `score = default_rank_bonus + context_bonus + quiz_weight·quizMatch + click_weight·log1p(rows[key]) + click_weight·log1p(Σ genres[g])`.
- **נעוצות:** מחוץ לניקוד. הן מופיעות במקטע "📌 השורות שלי" בראש הדף, בסדר שהמשתמש קבע.
- **מוסתרות:** לא מוצגות. בתחתית המקטע שלהן מופיע "הוסתרו N · הצג". אפשר לבטל הכל ב"איפוס הסידור".
- **סדר המקטעים:** לפי סכום הניקוד של 3 השורות המובילות בכל מקטע. כך מקטע עם שורה אחת אהובה לא קופץ בגלל שורה בודדת.
- **יציבות:** הניקוד מחושב פעם אחת בטעינה. לחיצה תוך כדי ביקור מעדכנת את הפרופיל, אבל משפיעה רק **בביקור הבא**.

### 7.3 שאלון "מה בא לך?" (`taste_quiz` ב-config)
מוצג פעם אחת, כרטיס מעל המקטעים, למי שאין לו פרופיל. אפשר לבחור עד 3, או לדלג:
| key | תווית | genres | sections |
|---|---|---|---|
| `party` | 🪩 מסיבות | g_parties | parties, tonight |
| `live` | 🎤 הופעות | g_live | live |
| `stage` | 🎭 במה וסטנדאפ | g_stage | stage |
| `out` | 🍸 ברים ובילוי | happy_hour, open_bar | out |
| `family` | 👨‍👩‍👧 עם הילדים | g_kids | family |
| `culture` | 🖼️ תרבות והעשרה | g_culture | culture |
| `food` | 🍽️ אוכל | g_food | food |
| `sport` | 🏃 ספורט | g_leisure | body |

השאלון המלא הקיים (`Quiz.tsx`) שומר בפרופיל גם את הז'אנרים שנבחרו בו, דרך `finish()`.

### 7.4 "מצא שורה"
- **מה הוא מחפש:** כפתור 🔎 בסרגל הקפיצה פותח חיפוש בכותרות ובתתי-הכותרות של `t.rails` ו-`t.sections` בשפה הנוכחית, כולל השורות שמאחורי "עוד" והשורות המוסתרות. מוסתרת מסומנת "מוסתרת · הצג".
- **בבחירה:** המקטע נפתח, `LazyRow` מקבל `near=true`, הדף גולל לשורה, והשורה מודגשת לרגע.

---

## 8. ספירת ביצועים לכל שורה (שלב 4)

- **צפייה:** נספרת כשחצי מהשורה על המסך. פעם אחת לכל שורה בביקור.
- **לחיצה:** לחיצה על כרטיס בשורה, נרשמת לפני הניווט.
- **שליחה:** `sendBeacon('/events/rails/hits', {views:[≤150 keys], clicks:[keys]})` אחד, ב-`pagehide`.
- **בשרת:**
  - המפתחות נבדקים מול ה-config, ומפתח לא מוכר נזרק.
  - rate limit חדש: `rate_limits.rail_hits`.
  - כתיבה ב-thread ברקע, ב-upsert אחד (`ON CONFLICT DO UPDATE`), בתבנית של `record_later`. **לא** SessionDep.
- **טבלה:** `rail_stats(rail TEXT, day DATE, views INT, clicks INT, PRIMARY KEY(rail, day))`. נמחקת אחרי `keep_days`.
- **Admin:** טאב חדש "שורות", בנוי על טאב Clicks. לכל שורה: כותרת, מקטע, צפיות, לחיצות ו-CTR ל-7 ול-30 ימים. מיון לפי כל עמודה. סימון "חלשה" לפי `min_views` ו-`min_ctr` מה-config. השינוי עצמו (הורדה או הסרה) נעשה ב-config הקיים.
- **פרטיות:** אין IP, עוגייה, user agent או מזהה מבקר. רק מונים לשורה וליום.
- **מתי:** אפשר לשלוח את השלב הזה **ראשון**, כדי לאסוף נתוני בסיס לפני שהדף משתנה.

---

## 9. משתמש רשום (שלבים 5-6)

### 9.1 סנכרון (שלב 5)
- **טבלה:** `user_home_profiles(user_id PK FK→users.id ON DELETE CASCADE, data JSON, v INT, rev INT, updated_at)`.
- **API:**
  - `GET /api/me/home-profile`
  - `PUT /api/me/home-profile` עם `{data, rev}`. אם ה-`rev` לא תואם, מוחזר 409 יחד עם הנתון העדכני.
  - `POST /api/me/home-profile/merge` עם `{data}`, שמחזיר את הפרופיל הממוזג.
- **מיזוג,** בפונקציה אחת בשרת:
  - `hidden` ו-`pinned`: איחוד, בשמירה על הסדר, עם התקרות.
  - `rows` ו-`genres`: סכום, ואז קיצוץ.
  - `quiz`: החדש מנצח.
  - `learn`: OR, ורק אם ההסכמה נרשמה בחשבון עם חותמת זמן.
- **בדפדפן:** העתק של `useMergeOnSignIn` מ-useSaved. בכניסה הראשונה: merge, ואחריו PUT מושהה על כל שינוי. ה-store המקומי נשאר cache.
- **התנתקות:** הפרופיל המקומי מתאפס (D3).

### 9.2 לוחות אישיים (שלב 6)
- **טבלה:** `user_dashboards(id, user_id FK CASCADE, name VARCHAR(60), position INT, items JSON, is_home BOOL DEFAULT false, created_at, updated_at)`.
- **פריט:** `{type:"row", key}` או `{type:"filter", criteria: Criteria, title}`. `Criteria` מ-`alerts/criteria.py`.
- **API:** CRUD תחת `/api/me/dashboards`, עם `max_dashboards` (5) ו-`max_items` (20) מה-config. משתמש אחר מקבל 404.
- **בדפדפן:**
  - נתיב `/my/:id`.
  - פריט מסוג row נשלף מה-`useRails` המשותף, ופריט מסוג filter נטען דרך `useEvents` הקיים.
  - רינדור עם `Rail` ו-`LazyRow`, כמו `ForYouRow`.
  - "➕ הוסף ללוח" ב-`RowMenu` ובמסננים. "🏠 קבע כדף הבית".
  - מי שקבע לוח כבית רואה אותו בכניסה, עם קישור "לכל השורות".

---

## 10. פרטיות ומשפט

- **`spotx-home`** נכנס לטבלת `STORAGE` ב-`consent.tsx` ולטבלה ב-/privacy, בקטגוריה **necessary**. הסתרה, נעיצה ושאלון הם פעולות שהמשתמש ביקש במפורש, והם לא נשלחים.
- **למידה פסיבית מלחיצות** (`learn`): **כבויה כברירת מחדל** (D1). מתג "התאם את הדף לפי מה שאני לוחץ" בתחתית הדף ובהגדרות. למשתמש רשום ההסכמה נרשמת עם חותמת זמן, כמו ההסכמה לדיוור.
- **`rail_stats`** אנונימי ומצטבר. מוסיפים שורה ב-Privacy.tsx: "ספירה מצטברת של צפיות ולחיצות לכל שורה בדף הבית, בלי פרטים מזהים".
- **הלוחות והפרופיל בחשבון** נמחקים עם החשבון (CASCADE), ונכללים בבקשת "הורד את המידע שלי" אם יש כזו.

---

## 11. נגישות, RTL ומובייל
- **סרגל הקפיצה:** `nav` עם `aria-label`, ומעבר בין הכפתורים בחיצים. המקטע הפעיל מסומן ב-`aria-current`.
- **"עוד":** `button` עם `aria-expanded`. אחרי הפתיחה הפוקוס עובר לשורה הראשונה שנפתחה.
- **תפריט השורה:** מקלדת מלאה ו-Escape לסגירה. שטח לחיצה של לפחות 44px במובייל.
- **RTL:** כל החצים והכיוונים לפי `dir`.
- **מובייל:** הסרגל בגובה 44px, בלי פס גלילה גלוי, עם צל בקצה שמסמן שיש עוד.
- **תנועה מופחתת:** `prefers-reduced-motion` מבטל גלילה חלקה.

## 12. ביצועים (תקציב)
| פריט | תקציב |
|---|---|
| `layout` בתשובה | עד 4KB |
| פרופיל | עד 4KB |
| `arrange()` | עד 5ms על טלפון בינוני (116 שורות) |
| DOM בטעינה | לא יותר מהיום (6 שורות מיד, השאר עצלות. מה שמאחורי "עוד" לא נוצר) |
| `hits` | בקשה אחת לביקור, עד 3KB |
| שרת | אין שאילתה חדשה ב-`/events/rails`. `hits` נכתב ברקע |

---

## 13. בדיקות

**Python (pytest):**
- **ה-validator:** כפילות, מפתח לא מוכר (אזהרה), `default_section`, שעות.
- **`layout`:** קיים ב-compact וזהה בין בקשות. כש-`enabled=false` הוא `None`.
- **כותרות:** לכל מקטע יש כותרת בעברית ובאנגלית.
- **`rail_stats`:** upsert, שתי בקשות מקבילות ראשונות, מפתח לא מוכר, rate limit, וסטטיסטיקה לפי ימים.
- **`home-profile`:** מיזוג (איחוד, תקרות, 409), `no-store`, CASCADE.
- **`dashboards`:** CRUD, בעלות (404), תקרות, criteria לא חוקי.

**Web unit (vitest, החלטה D4):**
- **`arrange`:** כל שורה מגיעה למקטע. `show` ו"עוד". כלל שעה שעובר חצות. שבת. חג. אזור. נעוץ ומוסתר. ניקוד. יציבות (אותו קלט, אותו פלט).
- **`profile`:** `migrate` (פגום, v0, עתידי), קיצוץ ל-4KB, `setItem` שזורק שגיאה.

**E2E בדפדפן (Playwright מקומי, לא מול פרודקשן):**
1. הסרגל קיים. קפיצה למקטע. "עוד" פותח שורות. אין קפיצות בתצוגה.
2. שעון מזויף (`page.clock`): 23:30 מקדם לילה, שישי 09:00 מקדם סופ"ש ואוכל.
3. נעיצה והסתרה, שנשמרות אחרי reload. "איפוס הסידור".
4. localStorage חסום (initScript שזורק שגיאה): הדף נטען, בלי התאמה.
5. localStorage מלא: אין קריסה.
6. "מצא שורה" מגיע לשורה מספר 90 שמאחורי "עוד".
7. beacon נשלח ב-pagehide.
8. שני contexts של הדפדפן עם אותו משתמש בדיקה: נעיצה מסונכרנת. לוח שנקבע כבית מופיע.
9. דסקטופ וטלפון (390px), עברית ואנגלית.

**לפני כל דחיפה:** ruff, pyrefly, `tsc`, build, החבילה המלאה, E2E מקומי, וסוכן סוקר עצמאי על ה-diff.

---

## 14. שלבים, דחיפות וביטול

| דחיפה | שלבים | מתג ב-config | ביטול |
|---|---|---|---|
| 1 | 4 (מונים, `stats`), ו-1+2 (`enabled`) | `home_layout.stats`, `home_layout.enabled` | לכבות ב-admin |
| 2 | 3 (`personal`) | `home_layout.personal` | לכבות: `arrange` מתעלם מהפרופיל |
| 3 | 5, ואחריו 6 | `accounts.home_sync`, `dashboards.enabled` | לכבות: הממשק נעלם, הטבלאות נשארות |

**קריטריון קבלה לכל שלב:**
- כל הבדיקות ירוקות.
- E2E מקומי עבר.
- הסוקר לא מצא באג.
- 24 שעות בפרודקשן בלי שגיאות JS חדשות ובלי 503 חדשים.
- המדד של השלב נמדד ומוצג.

## 15. סיכונים
| סיכון | השפעה | מניעה |
|---|---|---|
| שורה נעלמת (לא שובצה, או שובצה למקטע ריק) | תוכן אבוד | `default_section` וטסט "כל מפתח מגיע למקטע" |
| admin מוחק שורה שנעוצה אצל משתמשים | נעיצה מתה | מתעלמים ממנה, והיא נמחקת בקיצוץ |
| הדף קופץ בגלל מיקום או פרופיל | חוויה רעה | הסדר נקבע פעם אחת. מיקום מאוחר מוחל רק מתחת לקפל או בביקור הבא |
| localStorage מתמלא | כתיבה נכשלת | 4KB ותקרות, try/catch ומעבר לזיכרון |
| עומס מ-`hits` | pool / DB | beacon אחד לביקור, thread ברקע, upsert, rate limit |
| פרסונליזציה ששוברת את המטמון המשותף | עומס גדול | אסור פרמטר אישי ב-`/events/rails`. נאכף בטסט |
| טסטים קיימים שמחליפים `home_rails.rows` | נשברים | מפתח לא מוכר הוא אזהרה. `layout` אופציונלי |
| ממשק עמוס מדי | המטרה לא מושגת | "עוד" אחרי 3-4, מקטע ריק מוסתר, נתוני `rail_stats` לגיזום |

## 16. החלטות פתוחות (לבעלים)
| # | שאלה | המלצה |
|---|---|---|
| D1 | למידה פסיבית מלחיצות: כבויה עד שהמשתמש מפעיל, או פעילה כברירת מחדל? | **כבויה עד הפעלה.** נעיצה, הסתרה ושאלון עובדים בכל מקרה |
| D2 | כותרות מקטעים: רק ב-i18n, או גם he/en ב-config? | **גם ב-config**, עם i18n כגיבוי (בלי ערכים בקוד) |
| D3 | התנתקות במכשיר משותף: לאפס את הפרופיל המקומי? | **לאפס** |
| D4 | להוסיף vitest ו-Playwright ל-web (פיתוח בלבד, לא ב-image)? | **כן** |
| D5 | לספור הסתרות ונעיצות בשרת? | **לא** (דורש שליחת אירוע אישי) |
| D6 | מפת המקטעים ב-§5: לאשר או לשנות? | לאשר כנקודת פתיחה. משנים ב-admin לפי `rail_stats` |
| D7 | כללי ההקשר ב-§6: לאשר או לשנות? | לאשר כנקודת פתיחה |
| D8 | שלב 4 (מונים) ראשון, כדי לקבל נתוני בסיס לפני שינוי המבנה? | **כן**, אפשר כבר בדחיפה הבאה |
