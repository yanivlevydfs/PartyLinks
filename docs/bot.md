# The Telegram bot

People write to the SPOTX bot ([@spotxilbot](https://t.me/spotxilbot)) what they look for and get event
cards with ticket links. Telegram only, no account: the bot's alerts, reminders and follows belong to the
chat (`bot_*` tables), not to a site account ([accounts](accounts.md)).

Not built: a WhatsApp bot and a WhatsApp channel (WhatsApp channels have no posting API).

## What it does

- **Search in plain words**, Hebrew or English: a style, a place, a time, a price, an artist or a venue
  ("טכנו בתל אביב בסופ״ש", "הופעה בחיפה מחר", "something free tonight", "Infected Mushroom"). Chat words
  ("מה יש", "תמצא לי", "please", `search.FILLER`) are dropped. The rest goes to the site's own search
  (`search.smart_filters` through `api.build_event_filters`), so the bot finds what the site finds: every
  category by its label and the words people use for it (`search.synonyms` in config/settings.yaml: "סרט", "הצגה", "הרצאה",
  "תערוכה", "סיור", "movie"...), a day by number ("ב-7.11", "7/11/26"). The site's search box reads the
  same way, and when nothing is found it widens as the bot does (without the date, then without the place)
  and says so (`/events` → `widened`, `widened_q`).
- **Follow-ups** within `bot.memory_minutes`: "ומחר?", "ובחיפה?", "and in Haifa?", "ועד 80" replace that
  part of the last search. "עוד" / "more" shows the next cards.
- **Cheapest first** ("הכי זול", "cheapest"), and **near me**: share a location (the 📍 button) for events
  within `bot.near_km`, nearest first, each with its distance. A follow-up of a near-me search ("ומחר?",
  "הכי זול") stays near, unless it names a place.
- **No results:** the bot widens the date, then the place, and says what it did; still nothing: "did you
  mean" (a button), and an offer to alert when it shows up.
- **Cards:** picture (a JPEG crop, `/images/{id}/mail-1104x552.jpg`), name, day and time in the venue's
  clock, venue and city, weather (the site's MET cache, ~10 days ahead), price or free entry or sale, and two
  buttons: 🎟 tickets (`/go/{id}?at=tg`: counted, UTM `utm_content=tg`) and ℹ️ details (the event page).
- **Alerts:** 🔔 under a search, then a confirm; or ⭐ (below). Never created any other way. The worker matches new events
  every `bot.alert_interval_minutes` and sends at most `alert_max_events` cards a message and
  `alert_max_per_day` a day per chat (0, the default since 3.12.2026: no daily cap). No event is sent twice, past events never. At most once: an alert is
  marked sent before it goes out, so one cut short is never resent from its start. Sending a message marks
  the rest of that alert's backlog sent too; a match not sent within `bot.alert_stale_hours` (24) is dropped,
  and a chat that blocks the bot loses what was waiting: no late news. (The site's alerts hold what is over
  their daily cap instead; both kinds side by side: [alerts](alerts.md).)
- **⭐ Follow an artist or a venue** (`core/follow.py`): ⭐ under a card offers its venue and first
  `bot.follow_artists` artists, or a typed "עקוב אחרי עומר אדם" / "תעדכן אותי על הבארבי" / "follow Barby"
  (`bot.follow_words`, `bot.follow_fillers`) offers the artists and venues of upcoming events that fit (the
  exact name, else those containing it), plus a word alert. The tap is the consent: it saves. An artist alert
  matches a whole name of the lineup (`db.lineup_has`, the artist page's match), a venue alert the venue's
  name in any case: never the name in a title or description. Sent as "🎤 New from …" / "📍 New at …". A word
  alert of the same name becomes the exact one. `/alerts` shows each with 🔔 / 🎤 / 📍.
- **Inline mode:** "@bot jazz tonight" in any chat offers up to `bot.inline_results` cards to send there
  (no weather: Telegram asks on every keystroke; at most `bot.inline_per_minute` per user).
- **Commands:** `/start`, `/alerts` (tap one to delete it), `/lang` (Hebrew / English; until chosen, the
  language follows the letters of each message), `/help`, `/stop` (deletes the chat's row and its alerts).
- Private chats, and in groups `/find` only (below). Stickers, voice and photos get a friendly "text or location".
- **👥 Friends' groups** (`core/group.py`, `telegram/group.py`): added to a group, the bot posts one intro
  (in the group title's language, Hebrew by default): `/find <words>` or "@bot techno tonight", and that it
  keeps nothing about members, only the group's id while it is in it. `/find` (or a mention with words) runs
  the private chat's search and sends up to `bot.group_results` (3) cards with 🎟 and ℹ️ only (⏰ 👁 alerts
  are personal: private chat), then one native poll "לאן הולכים?" / "Where are we going?" (not anonymous,
  one answer): the events' titles (cut to Telegram's 100 characters) and "🤷 אף אחד" / "🤷 None". No entry
  screen and nothing per member: `bot_groups` holds the group's id and language, deleted when the bot is
  removed (a `my_chat_member` update; the usage rows are unlinked, as /stop does) or the group becomes a
  supergroup. Privacy mode stays on: the bot never sees the rest of the group's talk. `bot.messages_per_minute`
  per group, then silence. Counted as `group_join`, `group_find`, `group_poll`. Groups' command menu shows
  `/find` only (`BotCommandScopeAllGroupChats`).

## Under every card

A second row of buttons: ⏰ 👁 🔁 ➕. They carry the event's short number (`bot_refs`: callback data is at
most 64 bytes, an event id may be longer); an event that is over answers "no longer available".

- **⏰ Remind:** a message `bot.reminder_hours` before the start (default 24 h and 2 h; only those still
  ahead), with the card and fresh weather, saying how long is left. A second tap cancels.
  At most `bot.max_reminders` events a chat.
- **👁 Watch:** a message when the price drops by at least `bot.watch_min_drop_percent`, when it sells out,
  and when tickets are back. A second tap stops. At most `bot.max_watches` a chat.
- **🔁 Similar:** up to `bot.similar_results` upcoming events of its genres in its area (else its genres,
  else its area), never the event or another listing of it.
- **➕ More:** 📅 an `.ics` file (the `icalendar` library: Apple, Outlook, any calendar) and a Google Calendar
  link, the same entry as the site's "add to calendar"; 👥 "who's coming?": a site plan (`plans`, the page
  `/plan/{id}`) with a Telegram share button. (⭐ follow moved to the card itself, 30.11.2026.)
- **➕ 📍 How to get there** (`core/navigate.py`): the venue as a Telegram map pin (`send_venue`) with Waze
  and Google Maps buttons; no coordinates: says so, with the address. A place (a bar, a restaurant: a
  `happy_hour` listing or an Ontopo match) also gets what the site's place page shows
  (`placeinfo.details.place_details`): opening hours, the phone (+972, tap to call), Ontopo booking
  (`place_info.ontopo_booking`, `?source=spotx`) or its own booking link, and the website. Counted as
  `navigate` and `place_info` in the bot tab.
- **/reminders** (and the keyboard's ⏰ button): the chat's reminders and watches; a tap deletes one.
- **/digest:** opt-in only. Every `bot.digest_weekday` at `bot.digest_hour` (default Thursday 12:00), up to
  `bot.digest_results` weekend picks (`core/picks.py`: the most clicked in the last week first), for
  everything or for the chat's last search. At most once a week.
- **☀️ Daily tip** (`core/daily.py`, `/daily` and a menu button): opt-in only, then an area (the menu's
  areas, or all of Israel); the taste is the chat's last search without its place and date, else everything.
  Every day at `bot.daily_hour` (default 10:00) up to `bot.daily_results` (3) of tonight's picks
  (`core/picks.py`) for that area and taste. Nothing tonight: no message. At most once a day
  (`bot_chats.daily_sent_on`); an event is on one night only, so a tip never repeats one. A second `/daily`
  (or the button) stops it; `/stop` and "Decline" delete it with the chat's row. Counted as `daily_on`,
  `daily_off`, `daily_sent`; subscribers in the bot tab.

## The broadcast channel (built, not in use)

`bot.channel_id` is empty in `config/settings.yaml` (1.12.2026), so nothing is posted. Set `bot.channel_id` (`@name` or `-100...`) and make the bot an admin of that Telegram channel. Every day at
`bot.channel_hour` it posts up to `bot.channel_results` of tonight's picks (on `bot.digest_weekday`: the
weekend's), never an event it posted there before (`bot_channel_posts`). The channel's cards have the
ticket and details links only.

## Usage statistics (the admin's bot tab)

`GET /admin/api/bot` and the admin's **bot** tab (`web/src/bot/AdminBot.tsx`): whether the bot runs (token,
secret, webhook, channel, digest time), the chats, those active and new in 7 days, those that blocked the
bot, active alerts, pending reminders, watches, digest and daily tip subscribers, channel posts; over a chosen period:
people, messages, searches, inline queries, ticket clicks from the bot's cards (`/go/...?at=tg`), each per
day, what the bot did (by kind), top searches and searches that found nothing. Rows in `bot_usage` carry a
hash of the chat id, never the id; `/stop` unlinks them; kept `bot.usage_days`.

## The entry screen and the menu

- **Entry screen** (`core/consent.py`): the first message of a new chat, whatever it is, gets the banner
  (`bot.banner_url`, default the site's `/bot-banner-he.png` and `-en.png`, made by
  `scripts/bot_banner.py`; the welcome after "I agree" shows the chat's language) with what the bot does, that it is free, a
  disclaimer and what it keeps, in Hebrew and English, and "I agree" / "Decline". Before "I agree" nothing
  is kept: no `bot_chats` row, no usage tag. "Decline" deletes whatever there was. A chat silent for
  `bot.inactive_days` (365) is deleted with its alerts, reminders and watches. The site's privacy page has
  a section on the bot.
- **Menu** (`core/menu.py`, `/menu`, the 🏠 keyboard button, and under the welcome): categories (the
  site's genre groups, then a group's genres), areas (the six regions and abroad) and dates (tonight,
  tomorrow, the weekend, this week), plus free, near me, my alerts, my reminders and English / עברית.
  Every button carries the whole choice (`m:<screen>:<genre>:<area>:<when>`, under 64 bytes), so the menu
  keeps no state; the pickers replace the pressed message instead of adding one. A choice runs as the
  site's search words ("טכנו בצפון בסופ״ש"), so "more", 🔔 alert me and "and tomorrow?" work on it; under
  its results a bar changes one part and keeps the others.
- **🔥 Top of the week and holidays** (`core/highlights.py`): a menu row with 🔥 the site's weekly top
  (`weekly_top.core.top`, the /top page's events in its order; also asked in words: "הכי חם השבוע", "what's
  hot this week") and a button for each holiday starting within `holiday_pages.rail_days` (like the home
  page's holiday row; its icon from `holiday_pages.icons`, 🎊 when it has none), with the holiday page's
  events (`holiday_pages.core.where`, soonest first). A season holiday (`holiday_pages.seasons`: Christmas,
  Ramadan, the Eids, both Easters, the Mawlid, Nabi Shu'ayb, Family Day) lists only its own genre's events, not
  everything on its dates. A day of mourning or memorial (`partylinks.mourning`, the `mourning:` block: Yom
  HaShoah, Memorial Day, Tisha B'Av, Yom Kippur, the 24 Tishrei and 7 October memorial days, Rabin's day, the Ethiopian Jews' memorial day on Jerusalem Day) is never on a holiday's
  list (`mourning.core.outside`, all its events: Independence Day's eve is Memorial Day until 20:00), and while
  its hours are on (from `mourning.ahead_hours` before) no holiday button shows (`mourning.core.quiet`). The
  picks, daily tip, channel and digest (`core/picks.py`) drop the parties starting in those hours up to their
  last day (`mourning.core.clauses(until=...)`). No holiday that close: no button. `bot.results` cards a page; "more" carries its offset in
  the button (`hl:t:<n>`, `hl:h:<key>:<n>`). Counted as `top` and `holiday` in the bot tab.
- **🌙 Plan my evening** (`core/evening.py`): a menu button and words ("תכנן לי ערב בתל אביב", "plan an
  evening in Haifa tomorrow"). The place and date are read like any search (tonight by default); no place:
  the chat's last search's place, else the area buttons. Of the first `bot.evening_tries` events found, the
  first with places around it gets the site's evening (`evening.plan.plan`, as on an event's page: the
  nearest of each `evening.steps`), sent as labelled cards in the site's order: 🍸 before (happy hour), 🍽️
  before (dinner), 🎉 the event, 🍻 after (a bar or late food open in the 3 hours after it ends, by the place's opening
  hours, not its happy-hour slot; an event with no end lasts `evening.assumed_hours`), each place with its walk from the event. No
  event has any: the first event alone. 🔁 "another evening" carries the search and the next offset
  (`ev:<n>:<words>`, dropped when over 64 bytes): no state. Counted as `evening` in the bot tab.
- **Hebrew first**, like the site: English only when the user writes English or picks it.
- **On the site** (`web/src/bot/TelegramFab.tsx`): a floating Telegram button on every page except /admin,
  bottom-right on desktop and phones (the accessibility button has bottom-left; on phones it sits above the
  tab bar and the event page's buy bar). Shown only while the bot runs (`GET /site` gives its `telegram`
  @name), opening `t.me/<bot>?start=widget`. A speech bubble beside it ("Looking for a party? Ask our bot")
  can be closed and stays closed for 30 days; the button stays. It replaced the home page's banner
  (TelegramPromo, desktop only).
- **🗺 SPOTX inside Telegram** (`core/webapp.py`, `web/src/bot/telegramApp.ts`): a Mini App, no login. The
  private chat's menu button (beside the typing box) is "🌐 SPOTX", and the 🏠 menu has a "🗺 פתיחת האתר / Open
  SPOTX" row; both open `site.base_url` + `/?src=tg-app` in Telegram's webview (https only: on localhost the
  menu button stays the command list and the row is not shown). Only with `src=tg-app` (kept in
  sessionStorage for the tab) does the site load `telegram.org/js/telegram-web-app.js`; with Telegram's
  `initData` it calls `ready()` and `expand()`, paints Telegram's bars in the site's background, hides the
  floating Telegram button, and opens outside links (`target=_blank`: tickets, maps, shares) in the browser
  with `openLink`, since a link left to the webview replaces the app. Ticket clicks from inside count as
  placement `tg-app` (`utm.PLACEMENTS`, `utm_content=tg-app`). The CSP lets `https://web.telegram.org` frame
  the site (Telegram Web runs Mini Apps in an iframe; its phone and desktop apps do not) and loads
  `https://telegram.org` scripts. No BotFather step: a menu-button Web App needs no `/newapp`.

## Code (`src/partylinks/bot/`)

| File | Role |
| --- | --- |
| `config.py` | the `bot:` settings block |
| `models.py` | `bot_chats`, `bot_alerts`, `bot_alert_hits`, `bot_state`, `bot_refs`, `bot_reminders`, `bot_watches`, `bot_channel_posts`, `bot_groups`, `bot_usage` |
| `core/understand.py` | a message -> search words, cheapest / near, follow-ups, chat commands |
| `core/find.py` | search through the site's filters and ranking; near me; widening |
| `core/card.py`, `core/forecast.py` | the event card and its weather line |
| `core/phrases.py` | everything the bot says, he / en, several ways each |
| `core/reply.py` | a `Reply`: text, cards and buttons, independent of the chat app |
| `core/consent.py`, `core/menu.py` | the entry screen ("I agree" / "Decline", deleting silent chats); the 🏠 menu |
| `core/conversation.py` | message / location / button -> a `Reply` (no chat app) |
| `core/alerts.py` | match new events, what is due, mark sent / blocked, prune |
| `core/follow.py` | ⭐ artist / venue alerts: typed "follow X", the card's picker, exact matching, saving any alert |
| `core/flood.py` | `bot.messages_per_minute` per chat |
| `core/refs.py` | events' short numbers for buttons; the extras every card needs |
| `core/event_actions.py` | the card's ⏰ 👁 🔁 ➕ buttons, /reminders |
| `core/remind.py` | reminders and watches: set, list, due, prune |
| `core/similar.py`, `core/calendar.py` | 🔁 similar events; 📅 the `.ics` file and Google link |
| `core/evening.py` | 🌙 plan my evening: an event and the site's evening around it |
| `core/daily.py` | ☀️ the daily tip: opt-in, its area and taste, tonight's picks once a day |
| `core/highlights.py` | 🔥 the week's top and the coming holidays' events in the menu (mourning days filtered) |
| `core/group.py`, `telegram/group.py` | 👥 groups: the intro, `/find` and mentions -> cards and a poll, removal |
| `core/webapp.py` | 🗺 the menu button and menu row that open the site inside Telegram (`?src=tg-app`) |
| `core/navigate.py` | 📍 the map pin, Waze / Google Maps, a place's hours, phone and booking |
| `core/picks.py`, `core/digest.py`, `core/channel.py` | "interesting events"; /digest; the broadcast channel |
| `core/usage.py`, `admin_routes.py` | usage rows and the admin's bot tab (`GET /admin/api/bot`) |
| `telegram/webhook.py` | `POST /bot/telegram`, starts the bot with the app, sets the webhook |
| `telegram/handlers.py` | Telegram updates -> the conversation |
| `telegram/render.py` | a `Reply` -> Telegram messages, inline results |
| `telegram/jobs.py` | the worker's jobs: alerts, reminders, watches (`bot:alerts`), digest (`bot:digest`), daily tip (`bot:daily`), channel (`bot:channel`) |

Hook lines in existing files: `api.py` (the route), `config.py` (`bot:`), `db.py` (the tables),
`scheduler.py` (the job), `security.py` (the webhook is outside the per-IP rate limit and needs no user
agent: all of Telegram's posts come from a few addresses; the CSP lets Telegram Web frame the site and
loads Telegram's script), `utm.py` (the `tg` and `tg-app` placements),
`alerts/matcher.py` (`new_event_ids`, shared), `web/src/pages/Admin.tsx` (the bot tab).

## Switching it on

1. In Telegram, talk to [@BotFather](https://t.me/BotFather): `/newbot`, then `/setinline` (a placeholder
   such as "techno tonight") for inline mode, and `/setjoingroups` Enable for friends' groups (privacy mode,
   `/setprivacy`, stays Enabled). Keep the token.
2. Railway variables of the web service (both processes read them):
   - `PARTYLINKS_BOT__TELEGRAM_TOKEN` = the token
   - `PARTYLINKS_BOT__TELEGRAM_WEBHOOK_SECRET` = a random string (1-256 of `A-Z a-z 0-9 _ -`), e.g.
     `python -c "import secrets; print(secrets.token_urlsafe(32))"` (16 characters at least, or the bot
     stays off; a wrong secret is a strike toward the site's ban, so it cannot be guessed)
3. Deploy. On startup the log says `bot: Telegram webhook at https://spotx.fun/bot/telegram`; the command
   menu is set in Hebrew and English.

Without the secret the bot stays off (logged): updates without it could be posted in anyone's name.
Changes in the admin's config tab apply when applied (the worker rebuilds its scheduler: the alert interval
and `enabled` too); the token and secret are read at startup.

**Locally:** use a second bot (its own token) and an https tunnel to localhost:8000 (for example
`cloudflared tunnel --url http://localhost:8000`), then set `PARTYLINKS_BOT__WEBHOOK_URL` to the tunnel's
address + `/bot/telegram`. Alerts run in the worker's scheduler, which is off locally (scraping is off
there); the search, cards, buttons and inline mode all work.

**Re-registering the webhook:** the web process sets it on every start (`setWebhook` with the secret, up to
`bot.start_attempts` (4) tries). After changing the token, the secret or `bot.webhook_url`, restart (or
redeploy) the web service.

## Settings (`bot:` in config/settings.yaml, 1.12.2026)

| Key | Value | |
| --- | --- | --- |
| `results` / `inline_results` | 5 / 10 | cards per answer / per inline query |
| `max_text_length` | 200 | longer messages are cut |
| `messages_per_minute` / `inline_per_minute` | 20 / 60 | per chat (or group) / per user; past it the bot asks to wait, inline gets no answer |
| `memory_minutes` | 60 | how long a follow-up ("ומחר?") continues the last search |
| `near_km` | 10 | "near me" radius |
| `max_alerts` | 10 | alerts per chat (word, artist, venue together) |
| `alert_interval_minutes` / `alert_max_events` / `alert_max_per_day` | 30 / 5 / 0 | alert job, cards per message, cards per chat a day (0 = no cap) |
| `alert_stale_hours` | 24 (code default) | an unsent match is dropped after this |
| `follow_artists` | 3 (code default) | ⭐ artist buttons per card (plus the venue) |
| `reminder_hours` / `max_reminders` | [24, 2] / 30 | ⏰ |
| `max_watches` / `watch_min_drop_percent` | 20 / 5 | 👁 |
| `similar_results` | 5 | 🔁 |
| `digest_weekday` / `digest_hour` / `digest_results` | 3 (Thursday) / 12 / 5 | 📬 /digest |
| `daily_hour` / `daily_results` | 10 / 3 | ☀️ /daily |
| `channel_id` / `channel_hour` / `channel_results` | empty / 16 / 5 | the channel (not in use) |
| `group_results` | 3 | 👥 `/find` cards before the poll |
| `evening_tries` | 10 | 🌙 events tried for an evening |
| `usage_days` / `inactive_days` | 180 / 365 | usage rows kept / a silent chat deleted |

Hours are Israel time. The admin's config tab changes any of them (applied when the worker applies the
version); the token and secret only from the environment.

## Troubleshooting

| Symptom | Where to look |
| --- | --- |
| The bot does not answer at all | The web log at startup: `bot: Telegram webhook at https://spotx.fun/bot/telegram` means it is on. `PARTYLINKS_BOT__TELEGRAM_WEBHOOK_SECRET is missing or shorter than 16 characters: the Telegram bot stays off`, `Telegram did not start after N attempts` or `Telegram webhook not set` say why not. `GET /admin/api/bot` shows token, secret and webhook. |
| Telegram's `getWebhookInfo` shows 403 errors | The secret Telegram sends differs from the variable: restart the web service so it registers again. |
| Alerts, reminders or the daily tip not sent | They run in the worker (`bot:alerts`, `bot:daily`...), not the web process: the worker's log, `bot: N alert, N reminder, N watch messages sent`, `bot <job> failed`. A chat that blocked the bot is logged `chat <hash> blocked the bot` and gets nothing. |
| Fewer alert cards than matches | The caps: 5 a message, 10 a chat a day, the rest dropped after 24 h (by design). |
| The channel posts nothing | `bot.channel_id` is empty; with one set, the bot must be the channel's admin (`bot channel ... not posted` in the log). |

## Tests

`tests/test_bot_understand.py` (real sentences -> search words; every misunderstanding found later becomes
a row), `tests/test_bot_conversation.py` (the conversation on a database), `tests/test_bot_telegram.py`
(rendering, the webhook's secret, the alert job with a fake bot), `tests/test_bot_features.py` (the card's
buttons, reminders, watches, similar, calendar, plans, follow, digest, channel, usage and the admin tab),
`tests/test_bot_navigate.py` (📍 the pin, its links and a place's info),
`tests/test_bot_highlights.py` (🔥 the week's top, a holiday's button and its events),
`tests/test_bot_menu.py` (the entry screen: nothing kept before "I agree", decline, silent chats; every menu
choice is search words and fits 64 bytes),
`tests/test_bot_evening.py` (🌙 an evening's steps in order, another evening, the area buttons),
`tests/test_bot_daily.py` (☀️ opt-in and out, tonight's picks sent once, nothing tonight, /stop),
`tests/test_bot_group.py` (👥 cards and a poll with trimmed options, group chatter ignored, removal deletes
the row, private chats unchanged).
`tests/test_bot_webapp.py` (🗺 the menu's web_app row and the menu button open `/?src=tg-app`, https only;
the headers let Telegram Web frame the site).
