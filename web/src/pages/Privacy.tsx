// Privacy and cookie policy (מדיניות פרטיות ועוגיות), per the Israeli Privacy Protection Law, 1981
// (Amendment 13) and the Privacy Protection (Data Security) Regulations, 2017.
// Contact details come from config (site.privacy) via GET /site; the storage table from consent.tsx.
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { StorageTable, useConsent } from "../consent";
import { Hero, HiddenEmail, useT, useTitle } from "../ui";

interface SiteInfo {
  name: string;
  privacy: { email: string; updated: string | null };
}

type Section = { title: string; body: string[]; list?: string[] };

const TEXT = {
  he: {
    title: "מדיניות פרטיות ועוגיות",
    intro: (name: string) =>
      `${name} ("האתר", "אנחנו") מרכז מידע על אירועים בישראל מאתרי כרטיסים ציבוריים. אנחנו מכבדים את פרטיותך ופועלים לפי חוק הגנת הפרטיות, התשמ"א-1981 (כולל תיקון 13 שנכנס לתוקף ב-14 באוגוסט 2025) ותקנות הגנת הפרטיות (אבטחת מידע), התשע"ז-2017. מסמך זה מסביר איזה מידע מעובד כשאתם גולשים באתר, למה, למי הוא מועבר, ומהן זכויותיכם. השימוש באתר אינו מחייב מסירת מידע, והוא נעשה מרצונכם החופשי.`,
    sections: [
      {
        title: "המידע שאנחנו אוספים",
        body: [
          "השימוש באתר אינו מחייב הרשמה: כל האירועים, החיפוש והמפה פתוחים לכולם בלי חשבון. מי שבוחר להתחבר עם Google או Facebook מוסר לנו את המידע המפורט בסעיף \"חשבון משתמש (רשות)\". מעבר לכך ולטפסי הרשות המתוארים למטה (פרסום אירוע, קידום, צור קשר), אין באתר רכישות; אירועים ממומנים מוצגים בלי שום מעקב אחריכם.",
          "כמו בכל אתר, השרת מקבל בכל בקשה מידע טכני: כתובת IP, סוג הדפדפן ומערכת ההפעלה (User-Agent), הכתובת המבוקשת ושעת הבקשה. המידע משמש אך ורק להפעלת האתר, לאבטחתו ולספירות אנונימיות:",
        ],
        list: [
          "הגבלת קצב בקשות וחסימה זמנית של כתובות שמבצעות סריקות או ניסיונות תקיפה. מונים אלה נשמרים בזיכרון השרת בלבד ונמחקים תוך דקות עד שעות.",
          "יומן שגיאות טכני (בקשות שנכשלו וחסימות), שנשמר לתקופה קצרה ונמחק במחזוריות.",
          "מוני צפיות בדפי אירועים (\"צפו\", \"צופים עכשיו\"): שורה אחת לכל אירוע, מבקר ויום, כשהמבקר הוא טביעה חד-כיוונית של כתובת ה-IP וסוג הדפדפן עם מפתח אקראי שמתחלף בכל הפעלה מחדש של השרת. כתובת ה-IP, עוגייה או סוג הדפדפן אינם נשמרים, אי אפשר לשחזר אותם מהטביעה, והשורות נמחקות כשהאירוע מסתיים (ולכל היותר אחרי שנה).",
          "לחיצות על קישורי כרטיסים נספרות לכל אירוע, בלי כתובת IP, עוגייה או סוג דפדפן. הקישור לאתר המוכר כולל תג שלנו (utm_source=spotx), כדי שהמוכר יידע שהביקור הגיע מאיתנו, ולא מי אתם.",
          "ספירה מצטברת של צפיות ולחיצות לכל שורה בדף הבית: רק כמה פעמים כל שורה נצפתה ונלחצה בכל יום, בלי כתובת IP, עוגייה, סוג דפדפן או כל פרט מזהה. הספירה נשמרת עד 400 יום.",
        ],
      },
      {
        title: "חשבון משתמש (רשות)",
        body: ["אפשר, אך לא חובה, להתחבר עם חשבון Google או Facebook כדי לשמור אירועים בכל מכשיר, לקבל התראות על מסיבות ואירועים שמתאימים לכם ועדכון שבועי. במקרה כזה:"],
        list: [
          "בכניסה עם Google אנחנו מקבלים ושומרים את מזהה חשבון ה-Google, כתובת הדוא\"ל, השם וכתובת תמונת הפרופיל. בכניסה עם Facebook: מזהה המשתמש של Facebook לאתר שלנו, כתובת הדוא\"ל, השם ותמונת הפרופיל, ולא את רשימת החברים, הפוסטים או כל מידע אחר. כתובת דוא\"ל זהה ב-Google וב-Facebook מחברת את שתיהן לאותו חשבון. איננו מקבלים את הסיסמה שלכם.",
          "נשמר גם מה שאתם יוצרים: אירועים ששמרתם, התראות (סוגי אירועים, אזורים, זמנים ומילות חיפוש שבחרתם), אילו אירועים התאימו להן ונשלחו אליכם, ושפת המיילים.",
          "מגדר (רשות): אם בחרתם לציין אותו (גבר, אישה או \"מעדיפים לא לומר\") בעמוד החשבון או כשאתם מצביעים בקבוצת יציאה, הוא נשמר בחשבון ובהצבעה, ומשמש רק לספירת המשתתפים בקבוצה (כמה גברים וכמה נשים מגיעים), למשל לאירועים עם איזון מגדרי. קבוצת יציאה שומרת גם את השם שהזנתם, את תשובתכם (מגיעים, אולי, לא) ואת פרטי ההסעה שבחרתם; ההצבעה נמחקת כשאתם יוצאים מהקבוצה, כשמארגן הקבוצה מוחק אותה, או עם מחיקת החשבון.",
          "העדכון השבועי בדוא\"ל נשלח רק למי שביקש אותו במפורש. אנחנו שומרים אם ביקשתם ומתי (חוק התקשורת, סעיף 30א), וכל מייל כולל קישור להסרה בלחיצה אחת.",
          "התחברות: תאריך יצירת החשבון והכניסה האחרונה, ועוגיית התחברות שרק טביעת ה-SHA-256 שלה נשמרת אצלנו. איננו שומרים כתובת IP או סוג דפדפן לצד החשבון.",
          "המטרות: הפעלת החשבון, שמירת אירועים, התראות, מיילים שביקשתם ואבטחה. איננו משתמשים במידע לפרסום ממוקד ואיננו מוכרים אותו.",
          "שמירה ומחיקה: המידע נשמר כל עוד החשבון קיים. אירוע שהסתיים נמחק מהשמורים ומההתראות. אפשר למחוק את החשבון בכל עת בעמוד \"החשבון שלי\"; המחיקה מיידית ולצמיתות.",
          "החשבון מיועד לבני 16 ומעלה.",
        ],
      },
      {
        title: "בקשת קידום אירוע (רשות)",
        body: ["בעל אירוע מחובר שממלא את טופס הקידום בעמוד \"קידום אירוע\" שולח לנו את שמו, שם ההפקה או העסק (לא חובה), כתובת דוא\"ל, טלפון נייד, האירועים שבחר, מה הוא רוצה לקדם והערות. המידע משמש רק כדי לחזור אליו בעניין הקידום ונשמר עד שהבקשה נמחקת. אפשר לבקש מחיקה בכל עת בכתובת שלמטה."],
      },
      {
        title: "פרסום אירוע (רשות)",
        body: ["משתמש מחובר שמפרסם אירוע בעמוד \"הוספת אירוע\" שולח לנו את פרטי האירוע (שם, תיאור, מועד, מקום, מארגן, אמנים, קישורי כרטיסים) והתמונות שהעלה, ואם ביקש קישור ממומן גם טלפון נייד. פרטי האירוע והתמונות מתפרסמים באתר אחרי אישורנו; השם, הדוא\"ל והטלפון של המפרסם אינם מתפרסמים. מהתמונות נשמרים רק עותקי WebP, והמידע הנלווה להן (EXIF, כולל מיקום GPS של טלפון) נמחק. אנחנו שומרים גם את מועד ההסכמה לתנאי השימוש. לבדיקת \"אני לא רובוט\" אנו משתמשים ב-Cloudflare Turnstile (Cloudflare, Inc., ארה\"ב), שמקבל לשם כך את כתובת ה-IP ונתונים טכניים של הדפדפן. המפרסם יכול למחוק אירוע שפרסם בכל עת באותו עמוד."],
      },
      {
        title: "טופס צור קשר (רשות)",
        body: ["מי ששולח הודעה בטופס שבעמוד \"צור קשר\" שולח לנו את שמו, כתובת דוא\"ל, נושא, קישור (לא חובה) וההודעה. המידע משמש רק כדי לענות לפונה, ונשמר עד שההודעה נמחקת. אפשר לבקש מחיקה בכל עת בכתובת שלמטה."],
      },
      {
        title: "בוט הטלגרם (רשות)",
        body: ["אפשר לחפש אירועים גם בבוט שלנו בטלגרם. הבוט שומר מידע רק אחרי שלחצתם \"אישור והמשך\" במסך הכניסה שלו:"],
        list: [
          "מזהה הצ'אט בטלגרם, השפה, החיפוש האחרון (כדי להמשיך אותו, כמו \"ומחר?\"), ומיקום ששיתפתם בעצמכם לחיפוש \"קרוב אליי\".",
          "מה שביקשתם במפורש: התראות, תזכורות, מעקב מחיר והסיכום השבועי.",
          "בטיפ היומי (/daily): האזור והטעם שבחרתם והיום שבו נשלח לאחרונה; /daily נוסף מבטל אותו.",
          "בקבוצת חברים הבוט לא שומר דבר על חברי הקבוצה, רק את מזהה הקבוצה ושפתה כל עוד הוא בה; הסרת הבוט מוחקת אותם.",
          "לסטטיסטיקת שימוש נשמר סוג הפעולה ומילות החיפוש, עם טביעה מקוצרת של מזהה הצ'אט ולא המזהה עצמו.",
          "צ'אט שאינו פעיל 12 חודשים נמחק עם כל המידע שלו. הפקודה /stop מוחקת הכל מיד, וגם \"ביטול\" במסך הכניסה.",
          "ההודעות עוברות דרך Telegram (Telegram FZ-LLC, איחוד האמירויות), שחלה עליה מדיניות הפרטיות שלה.",
        ],
      },
      {
        title: "מה אנחנו לא עושים",
        body: [],
        list: [
          "לא משתמשים בעוגיות פרסום או פרופיילינג, ולא בפיקסלים של רשתות חברתיות. סטטיסטיקת גלישה (Google Analytics) נטענת רק בהסכמתכם.",
          "לא מוכרים, לא משכירים ולא מעבירים מידע לצדדים שלישיים לשיווק.",
          "לא מצליבים מידע כדי לזהות אתכם, ולא מקבלים החלטות אוטומטיות שנוגעות אליכם.",
        ],
      },
      {
        title: "עוגיות ואחסון מקומי",
        body: [
          "עוגיות (Cookies) ואחסון מקומי (Local Storage) הם קבצים קטנים שאתר שומר בדפדפן. בלי הסכמה, האתר שומר רק פריטים הכרחיים להפעלתו, שאינם משמשים למעקב. סטטיסטיקת גלישה (Google Analytics, ששומרת עוגייה) ותוכן מצד שלישי שאינו הכרחי (מפת OpenFreeMap) נטענים רק לאחר שנתתם לכך הסכמה מפורשת, שאותה אפשר לשנות או לבטל בכל עת דרך \"הגדרות עוגיות\" בתחתית כל עמוד או בכפתור שלמטה.",
          "הטבלה הבאה מפרטת כל מה שנשמר במכשיר שלכם וכל צד שלישי שהדפדפן פונה אליו:",
        ],
      },
    ] as Section[],
    sections2: [
      {
        title: "צדדים שלישיים והעברת מידע לחו\"ל",
        body: [
          "האתר מתארח אצל ספק תשתית ענן (Railway, ארה\"ב), שמעבד עבורנו את התעבורה ואת יומני השרת. ספקי התשתית, ו-jsDelivr, Google ו-OpenFreeMap המפורטים בטבלה, נמצאים מחוץ לישראל; ההעברה נעשית בהתאם לתקנות הגנת הפרטיות (העברת מידע אל מאגרי מידע שמחוץ לגבולות המדינה), התשס\"א-2001, ולמדיניות הפרטיות של כל ספק.",
          "הגופנים באתר מאוחסנים בשרת שלנו, כך שלא נשלחת בקשה ל-Google Fonts. כרזות האירועים נשמרות ברובן בשרת שלנו; כשכרזה טרם נשמרה, היא נטענת ישירות מאתר הכרטיסים שפרסם אותה, בלי לשלוח לו את כתובת העמוד שממנו הגעתם.",
          "לחיצה על קישור לרכישת כרטיסים מעבירה אתכם לאתר חיצוני (כמו Go-Out, Eventer וכו'). אתרים אלה אינם בשליטתנו, וחלה עליהם מדיניות הפרטיות שלהם.",
          "כניסה עם Google מתבצעת בעמוד של Google (Google LLC, ארה\"ב), וכניסה עם Facebook בעמוד של Meta (Meta Platforms, Inc., ארה\"ב); כל אחד מהם מעביר לנו רק את פרטי החשבון שאישרתם. הסרת האפליקציה SPOTX מהגדרות Facebook מוחקת את החשבון אצלנו מיד. מיילים נשלחים דרך ספק הדיוור Resend (ארה\"ב), שמקבל לשם כך את כתובת הדוא\"ל ואת תוכן המייל בלבד.",
        ],
      },
      {
        title: "אבטחת מידע",
        body: [
          "האתר מוגש בחיבור מוצפן (HTTPS) ומוגן במדיניות אבטחת תוכן (CSP), בכותרות אבטחה ובחסימה אוטומטית של סורקי פגיעויות. הגישה לממשק הניהול מוגבלת למנהלי האתר (חשבון Google בהרשאת מנהל או אסימון גישה), וכתובות דוא\"ל ואסימוני התחברות אינם נרשמים ביומני השרת. אף שאנו נוקטים אמצעים סבירים, אין אבטחה מושלמת ברשת.",
        ],
      },
      {
        title: "הזכויות שלכם",
        body: ["לפי חוק הגנת הפרטיות, עומדות לכם בין השאר הזכויות הבאות:"],
        list: [
          "לעיין במידע עליכם המוחזק אצלנו (סעיף 13 לחוק).",
          "לבקש לתקן או למחוק מידע שאינו נכון, שלם, ברור או מעודכן (סעיף 14 לחוק).",
          "לבטל בכל עת הסכמה שנתתם, באותה קלות שבה נתתם אותה, דרך \"הגדרות עוגיות\". הביטול חל מכאן והלאה.",
          "למחוק בעצמכם את כל מה שנשמר במכשיר, דרך הגדרות הדפדפן (מחיקת נתוני אתרים).",
          "בעלי חשבון יכולים לעיין בפרטיהם, לתקן אותם ולמחוק את החשבון בעצמם בעמוד \"החשבון שלי\", ולהפסיק מיילים בקישור שבכל מייל.",
          "להגיש תלונה לרשות להגנת הפרטיות במשרד המשפטים (gov.il/he/departments/the_privacy_protection_authority).",
        ],
      },
      {
        title: "קטינים",
        body: [
          "חשבון משתמש מיועד לבני 16 ומעלה, והאתר אינו אוסף ביודעין מידע אישי מקטינים מתחת לגיל זה. חלק מהאירועים המופיעים באתר מוגבלים לגיל מסוים; האחריות לבדיקת הגיל ולמכירת הכרטיסים היא של המפיקים ואתרי הכרטיסים.",
        ],
      },
      {
        title: "שינויים במדיניות",
        body: [
          "אם נשנה את המידע שנשמר או את השימוש בו, נעדכן את המסמך ואת תאריך העדכון. שינוי שמחייב הסכמה יוביל להצגת חלון ההסכמה מחדש, וההסכמה הקודמת לא תחול עליו. הבחירה שלכם נשמרת בדפדפן ל-30 יום; אחרי זה, או אם תמחקו את נתוני האתר, נשאל שוב.",
        ],
      },
    ] as Section[],
    manage: "שינוי הגדרות עוגיות",
    contactTitle: "יצירת קשר",
    contact: "לשאלות, לבקשות עיון, תיקון או מחיקה, או לכל פנייה בנושא פרטיות:",
    email: "דוא\"ל",
    contactMissing: "כתובת הפנייה בנושא פרטיות תפורסם בקרוב.",
    consentId: "מזהה ההסכמה שלך (לציון בפנייה):",
    updated: "המדיניות עודכנה לאחרונה בתאריך",
    back: "לכל האירועים",
  },
  en: {
    title: "Privacy and cookie policy",
    intro: (name: string) =>
      `${name} ("the site", "we") gathers event listings in Israel from public ticketing sites. We respect your privacy and follow the Israeli Privacy Protection Law, 1981 (including Amendment 13, in force since 14 August 2025) and the Privacy Protection (Data Security) Regulations, 2017. This policy explains what data is processed when you browse the site, why, who receives it, and your rights. Using the site requires no personal details, and you use it of your own free will.`,
    sections: [
      {
        title: "What we collect",
        body: [
          "Using the site needs no sign-up: every event, the search and the map are open to everyone without an account. If you choose to sign in with Google or Facebook, you give us the data listed under \"User account (optional)\". Beyond that and the optional forms described below (posting an event, promotion, contact), the site has no purchases; sponsored events are shown without any tracking of you.",
          "Like every website, the server receives technical data with each request: IP address, browser and operating system (User-Agent), the requested address and the time. It is used only to run and protect the site and for anonymous counts:",
        ],
        list: [
          "Rate limiting and temporary blocking of addresses that scan or attack the site. These counters live in server memory only and are gone within minutes to hours.",
          "A technical error log (failed requests and blocks), kept for a short period and rotated.",
          "View counts on event pages (\"viewed\", \"watching now\"): one row per event, visitor and day, where the visitor is a one-way hash of the IP address and browser type with a random key that changes on every server restart. No IP address, cookie or browser type is kept, the hash cannot be turned back into them, and the rows are deleted once the event is over (after a year at most).",
          "Ticket-link clicks are counted per event with no IP address, cookie or browser type. The link to the selling site carries our tag (utm_source=spotx) so the seller knows the visit came from us, not who you are.",
          "Aggregate counts of views and clicks per home-page row: only how many times each row was seen and clicked each day, with no IP address, cookie, browser type or any identifying detail. The counts are kept for up to 400 days.",
        ],
      },
      {
        title: "User account (optional)",
        body: ["You may, but don't have to, sign in with a Google or Facebook account to keep saved events on every device, get alerts for parties and events that suit you, and a weekly update. If you do:"],
        list: [
          "When you sign in with Google we receive and store your Google account ID, email address, name and profile picture URL. With Facebook: your Facebook user ID for our app, email address, name and profile picture, and not your friends, posts or anything else. The same email on Google and Facebook links both to one account. We never receive your password.",
          "We also keep what you create: saved events, alerts (the event types, areas, times and search words you chose), which events matched them and were sent to you, and your email language.",
          "Gender (optional): if you choose to give it (man, woman or \"rather not say\") on your account page or when you vote in an outing group, it is kept on the account and the vote and used only to count who is coming in the group (how many men and women), e.g. for gender-balanced events. An outing group also keeps the name you entered, your answer (going, maybe, no) and the ride details you chose; the vote is deleted when you leave the group, when its organiser deletes it, or with your account.",
          "The weekly email update goes only to people who asked for it. We keep whether and when you asked (Communications Law, section 30A), and every email has a one-click unsubscribe link.",
          "Sign-in: when the account was created and last used, and a sign-in cookie of which we keep only a SHA-256 fingerprint. We store no IP address or browser type with the account.",
          "Purposes: running the account, saved events, alerts, the emails you asked for, and security. We don't use the data for targeted advertising and never sell it.",
          "Retention and deletion: data is kept while the account exists. An event that has ended is removed from saved events and alerts. You can delete the account at any time on \"My account\"; deletion is immediate and permanent.",
          "Accounts are for people aged 16 and over.",
        ],
      },
      {
        title: "Event promotion requests (optional)",
        body: ["A signed-in event owner who fills in the form on \"Promote your event\" sends us their name, production or business name (optional), email address, mobile number, the events they picked, what they want promoted and their notes. We use it only to get back to them about the promotion, and keep it until the request is deleted. You can ask for deletion at any time at the address below."],
      },
      {
        title: "Posting an event (optional)",
        body: ["A signed-in user who posts an event on \"Add an event\" sends us the event's details (name, description, date, place, organizer, artists, ticket links) and the pictures they uploaded, and a mobile number if they ask for a sponsored link. The event's details and pictures are published once we approve them; the poster's name, email and phone are never published. Only WebP copies of the pictures are kept, and their metadata (EXIF, including a phone's GPS position) is deleted. We also keep when the poster agreed to the terms. The \"I'm not a robot\" check is Cloudflare Turnstile (Cloudflare, Inc., USA), which receives your IP address and technical browser data for that purpose. The poster can delete their event at any time on the same page."],
      },
      {
        title: "Contact form (optional)",
        body: ["Sending a message with the form on \"Contact us\" sends us your name, email address, subject, a link (optional) and the message. We use it only to answer you, and keep it until the message is deleted. You can ask for deletion at any time at the address below."],
      },
      {
        title: "Telegram bot (optional)",
        body: ["You can also search events in our Telegram bot. It keeps data only after you tap \"I agree\" on its entry screen:"],
        list: [
          "Your Telegram chat ID, language, your last search (to continue it, as in \"and tomorrow?\"), and a location you shared yourself for a \"near me\" search.",
          "What you asked for explicitly: alerts, reminders, price watches and the weekly picks.",
          "For the daily tip (/daily): the area and taste you chose and the day it was last sent; a second /daily stops it.",
          "In a friends' group the bot keeps nothing about its members, only the group's ID and language while it is in it; removing the bot deletes them.",
          "For usage statistics we keep the kind of action and the search words, with a shortened fingerprint of the chat ID, not the ID itself.",
          "A chat inactive for 12 months is deleted with all its data. /stop deletes everything at once, and so does \"Decline\" on the entry screen.",
          "Messages pass through Telegram (Telegram FZ-LLC, United Arab Emirates), whose own privacy policy applies.",
        ],
      },
      {
        title: "What we don't do",
        body: [],
        list: [
          "No advertising or profiling cookies, and no social media pixels. Usage statistics (Google Analytics) load only with your consent.",
          "We don't sell, rent or share data with third parties for marketing.",
          "We don't combine data to identify you, and make no automated decisions about you.",
        ],
      },
      {
        title: "Cookies and local storage",
        body: [
          "Cookies and local storage are small files a website keeps in your browser. Without consent, this site stores only items it needs to work, never used for tracking. Usage statistics (Google Analytics, which sets a cookie) and non-essential third-party content (the OpenFreeMap map) load only after your explicit consent, which you can change or withdraw at any time from \"Cookie settings\" at the bottom of every page or with the button below.",
          "This table lists everything stored on your device and every third party your browser contacts:",
        ],
      },
    ] as Section[],
    sections2: [
      {
        title: "Third parties and transfers abroad",
        body: [
          "The site is hosted by a cloud infrastructure provider (Railway, USA), which processes traffic and server logs on our behalf. The hosting provider, and jsDelivr, Google and OpenFreeMap listed above, are outside Israel; transfers follow the Privacy Protection (Transfer of Data to Databases Abroad) Regulations, 2001, and each provider's privacy policy.",
          "Our fonts are served from our own server, so nothing is sent to Google Fonts. Event posters are mostly stored on our server; a poster not yet stored loads directly from the ticketing site that published it, without telling it which page you came from.",
          "Ticket links take you to external sites (Go-Out, Eventer, etc.). They are not under our control and their own privacy policies apply.",
          "Signing in with Google happens on Google's own page (Google LLC, USA), and with Facebook on Meta's (Meta Platforms, Inc., USA); each passes us only the account details you approve. Removing the SPOTX app in your Facebook settings deletes your account here at once. Emails are sent through the email provider Resend (USA), which receives only your email address and the email's content for that purpose.",
        ],
      },
      {
        title: "Security",
        body: [
          "The site is served over an encrypted connection (HTTPS) and protected by a Content Security Policy, security headers and automatic blocking of vulnerability scanners. The admin console is limited to the site's administrators (a Google account with admin rights, or an access token), and email addresses and sign-in tokens are never written to server logs. While we take reasonable measures, no security on the internet is perfect.",
        ],
      },
      {
        title: "Your rights",
        body: ["Under the Privacy Protection Law you have, among others, the right to:"],
        list: [
          "Review the data we hold about you (section 13 of the law).",
          "Ask us to correct or delete data that is wrong, incomplete, unclear or outdated (section 14).",
          "Withdraw consent at any time, as easily as you gave it, from \"Cookie settings\". Withdrawal applies from then on.",
          "Delete everything stored on your device yourself, in your browser settings (clear site data).",
          "Account holders can review, correct and delete their account themselves on \"My account\", and stop emails with the link in every email.",
          "Complain to the Privacy Protection Authority at the Ministry of Justice (gov.il/en/departments/the_privacy_protection_authority).",
        ],
      },
      {
        title: "Minors",
        body: [
          "User accounts are for people aged 16 and over, and the site does not knowingly collect personal data from minors under that age. Some listed events have age limits; checking age and selling tickets is the responsibility of the organizers and ticketing sites.",
        ],
      },
      {
        title: "Changes to this policy",
        body: [
          "If we change what is stored or how it is used, we will update this page and its date. A change that needs consent brings the consent window back, and earlier consent will not cover it. Your choice is kept in your browser for 30 days; after that, or if you clear the site's data, we ask again.",
        ],
      },
    ] as Section[],
    manage: "Change cookie settings",
    contactTitle: "Contact",
    contact: "For questions, requests to review, correct or delete data, or any privacy matter:",
    email: "Email",
    contactMissing: "The privacy contact address will be published soon.",
    consentId: "Your consent ID (quote it when contacting us):",
    updated: "This policy was last updated on",
    back: "All events",
  },
};

function Sections({ list }: { list: Section[] }) {
  return list.map((s) => (
    <section key={s.title}>
      <h2>{s.title}</h2>
      {s.body.map((p) => <p key={p}>{p}</p>)}
      {s.list && <ul>{s.list.map((x) => <li key={x}>{x}</li>)}</ul>}
    </section>
  ));
}

export default function PrivacyPage() {
  const { t: ui, lang } = useT();
  const t = TEXT[lang];
  useTitle(t.title);
  const { consent, openSettings } = useConsent();
  const site = useQuery({ queryKey: ["site"], queryFn: () => fetch("/site").then((r) => r.json() as Promise<SiteInfo>) }).data;
  const p = site?.privacy;
  const deletion = new URLSearchParams(location.search).get("deletion"); // Meta's data deletion status link
  const updated = p?.updated && new Date(p.updated + "T12:00:00Z").toLocaleDateString(ui.locale, { dateStyle: "long", timeZone: "UTC" });

  return (
    <>
      <Hero title={t.title} />
      <main className="wrap statement">
        {deletion && (
          <p role="status"><b>{lang === "en" ? "Your Facebook data deletion request was received: the Facebook data linked to it has been deleted." : "בקשת מחיקת הנתונים מ-Facebook התקבלה: הנתונים מ-Facebook שקשורים אליה נמחקו."}</b>{" "}
            <code dir="ltr">{deletion.slice(0, 32)}</code></p>
        )}
        <p>{t.intro(site?.name ?? "SPOTX")}</p>
        <Sections list={t.sections} />
        <StorageTable />
        <p><button className="c-btn" onClick={openSettings}>{t.manage}</button></p>
        <Sections list={t.sections2} />

        <h2>{t.contactTitle}</h2>
        <p>{t.contact}</p>
        {p?.email ? (
          <ul className="contact">
            <li>{t.email}: <HiddenEmail code={p.email} /></li>
          </ul>
        ) : (
          site && <p className="muted">{t.contactMissing}</p>
        )}
        {consent && <p className="muted">{t.consentId} <code dir="ltr">{consent.id}</code></p>}

        {updated && <p className="muted">{t.updated} {updated}.</p>}
        <p><Link to="/">{t.back}</Link></p>
      </main>
    </>
  );
}
