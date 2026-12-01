# Running the MCX bot on GitHub Actions (free)

This bot lives in its own repo and **shares the Angel One key and the Telegram bot with the NSE bot** - safe because it **never runs while the
NSE bot does**: on weekdays it refuses to start between 09:00 and 15:20 IST, both in the workflow and inside `main.py`. Nothing in the NSE
repo is changed, read or written by this bot.

Two jobs per trading day (GitHub stops a job after 6 hours):

| Job | IST | Does |
|---|---|---|
| **evening** | 15:30 → 21:25 | scans and alerts; at the end saves its open trades for the night job |
| **night** | 21:30 → 23:25 | picks the trades up; last new alert 21:45; **square-off 23:15**; final summary |

A timer that fires at the wrong hour (for example because of a time-zone slip in cron-job.org) is harmless: a run may only start inside the commodity hours, otherwise it logs "outside the commodity hours" and exits without logging in or sending anything.

## One-time setup (you do this; secrets are never shared in chat)

1. Repo **Settings → Secrets and variables → Actions → New repository secret** - add six **copies** of values the NSE bot already uses:
   `MCX_TELEGRAM_TOKEN`, `MCX_TELEGRAM_CHAT_ID`, `MCX_ANGELONE_API_KEY`, `MCX_ANGELONE_CLIENT_CODE`, `MCX_ANGELONE_PIN`, `MCX_ANGELONE_TOTP_SECRET`.
   Use your saved TOTP secret - **do not click "Enable TOTP" again** (it would break the NSE bot). Enable the **MCX segment** on the Angel One account.
2. After 15:20 or on a weekend: `python diagnose_angelone.py` and fix anything marked `FAILED` (see README).
3. Merge to the default branch (GitHub runs scheduled workflows only from there).
4. **Actions → "MCX options signal bot" → Run workflow** (after 15:20). Pick a `session`; for a test give a `session_end` a few minutes ahead (24-hour clock).

## The daily routine (how you know it is healthy)

| IST | What you should see (all start with 🛢 MCX) |
|---|---|
| ~15:30 | "The Indian market session is over - it is time for commodities. Commodity scanning has started" + 🟢 Bot started |
| ~15:35-15:45 | ✅ First scan done |
| 15:30-21:25 | 👀 heads-ups, 🚨 entry alerts, 🎯 targets, 🛑 stoploss |
| ~21:25-21:30 | 🔚 Evening session ended + 🔁 "Handing over to the night session" (if trades are open) |
| ~21:30 | 🌙 night session started, 🔁 "Picked up from the evening session" |
| 21:45 | last possible new alert |
| 23:00-23:15 | ⏳ square-off warning, then ⏰ square-off of anything still open |
| ~23:25 | 🔚 "Commodity day ended - everything is squared off" + summary |
| 23:45 / Saturday 11:00 | holiday notice (only before a holiday) / weekly review |

No start message within ~10 minutes of 15:30 or 21:30 = run the workflow by hand and check the timer. A failed or cancelled run sends
"MCX bot … session FAILED or was CANCELLED". Each run's `monitor.log`, `paper_trades.csv`, `trade_results.csv` are under **Artifacts** (90 days); the
journal, lab reports and `state/` (`positions.json` the evening-to-night hand-over, `oi_close.json` yesterday's open-interest readings) are on this repo's `journal-data` branch (created by the first run). Do not edit
or delete that file between the evening and night jobs.

## Free-minute budget

Two jobs ≈ 5.9 + 1.9 ≈ **8 hours/day** of runner time. A **public** repo has unlimited minutes (code, logs and artifacts
become public; secrets stay hidden). A **private** repo only gets 2,000 free minutes/month: keep the repo **public** (8 hours a day is about 10,000 minutes a month, far over 2,000).

## Reliable start: outside timer (cron-job.org) + backup slots

GitHub's scheduler is best-effort (it can start runs hours late or skip them). `bot.yml` has a primary and a backup slot per job (15:30 + 15:40
and 21:30 + 21:40 IST), **and** a free outside timer can call GitHub at the exact minute. Jobs queue one behind the other (concurrency group
`mcx-trading-bot`), and a queued extra exits at once if its session is over or if it is inside the NSE bot's hours. If the night job is late, the
open trades wait in `state/positions.json`; one left over from an earlier day is closed first thing.

1. **GitHub token (once):** profile → Settings → Developer settings → Personal access tokens → *Fine-grained* → only **this** repository →
   Repository permissions → **Actions: Read and write**. Longest expiry; set a renewal reminder. Never paste it anywhere but cron-job.org.
2. **cron-job.org jobs** (time zone **Asia/Kolkata**, Monday-Friday), each a **POST** to
   `https://api.github.com/repos/IvanAjith/Indian_commodities_bot/actions/workflows/bot.yml/dispatches` with body `{"ref":"main"}` and headers
   `Authorization: Bearer <token>`, `Accept: application/vnd.github+json`, `X-GitHub-Api-Version: 2022-11-28`, `User-Agent: mcx-bot-timer`,
   `Content-Type: application/json`, at **15:30** and **21:30**. The session is chosen from the clock.
3. Optional, same token: weekly review `…/weekly-review.yml/dispatches` Saturdays **11:00**; holiday notice `…/holiday-notice.yml/dispatches` daily **23:45**.

## Limits to know

- Not tick-live: scans take roughly a minute or two. Alerts are for options you place yourself; paper fills assume 1% slippage a side.
- Telegram commands work only while a session is running.
- Angel One may restrict API access by IP; GitHub runners change IP each run. If login fails you get "Bot could not start".
- A few minutes at the 21:25 hand-over have no stop checking (login + history load).
- Holidays: the bot decides from live data whether MCX is trading (so it can never skip a real day because of a wrong entry); the
  23:45 notice reads `market_holidays.json` - refresh it every December from mcxindia.com.
