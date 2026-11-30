# Running the MCX bot on GitHub Actions (free)

The bot runs as scheduled GitHub jobs: **two sessions every trading day** (morning 09:00-14:35 IST, evening 17:00-22:55 IST). Each one
logs in, scans continuously, sends Telegram alerts, squares off open paper positions, sends a summary and ends. GitHub stops any job
after 6 hours, which is why MCX's long day is split.

## One-time setup (you do this; secrets are never shared in chat)

1. Repo **Settings → Secrets and variables → Actions → New repository secret** - add all six:
   `ANGELONE_API_KEY`, `ANGELONE_CLIENT_CODE`, `ANGELONE_PIN`, `ANGELONE_TOTP_SECRET`, `TB_TELEGRAM_TOKEN`, `TB_TELEGRAM_CHAT_ID`.
   The Angel One account needs the **MCX (commodity) segment enabled**.
2. **Run `python diagnose_angelone.py` once** with the four `ANGELONE_*` variables set locally, and fix anything marked `FAILED`
   (the MCX data layer has not yet been run against a live login - see README).
3. Merge to the default branch (GitHub only runs scheduled workflows from there).
4. **Actions → "MCX options signal bot" → Run workflow** to test. Pick a `session` and, for a test, a `session_end` a few minutes
   ahead (24-hour clock). Outside market hours it starts and idles until that time.
5. **Stop any other copy of the bot** - two copies fight over Telegram.

## The daily routine (how you know it is healthy)

| IST | What you should see |
|---|---|
| ~09:00 | 🟢 Bot started (morning). No message by 09:15 = start it by hand (Run workflow) and check the timer |
| ~09:10-09:20 | ✅ First scan done (or 📅 Market closed if MCX did not open) |
| 09:10-13:50 | heads-ups, entry alerts, target/stoploss messages |
| 14:15 / 14:30 / 14:35 | end-of-day check-in for open trades · square-off · 🔚 Session ended + summary + 🧪 Nightly learning |
| ~17:00 | 🟢 Bot started (evening) - same pattern; alerts until 22:00, square-off 22:50, summary 22:55 |
| 23:45 | holiday notice, only when tomorrow is a full or partial MCX holiday |
| Saturday ~11:00 | 📚 Weekly review (if it has not arrived by 11:30, run **Weekly trade review** by hand) |

A failed or cancelled run sends "MCX bot … session FAILED or was CANCELLED". Each run's `monitor.log`, `paper_trades.csv` and
`trade_results.csv` are under **Artifacts** (90 days); journal, lab reports, scanned list and regime log are on the `journal-data`
branch (created automatically by the first run that closes a trade).

## Free-minute budget

Two sessions ≈ 5.6 h + 5.9 h ≈ **11.5 hours/day** of runner time. A **public** repo has unlimited minutes (code, logs and artifacts
become public; secrets stay hidden). A **private** repo only gets 2,000 free minutes/month: set repo variables `JOB_TIMEOUT_MIN`
low and run a single shorter session, or keep the repo public.

## Reliable start: outside timer (cron-job.org) + backup slots

GitHub's scheduler is best-effort (it can start runs hours late or skip them). `bot.yml` has a primary and a backup slot for each
session (09:00 + 09:10, 17:00 + 17:10 IST), **and** a free outside timer can call GitHub at the exact minute. Do not start a session
earlier than its open time by more than a few minutes: a 6-hour job started at 14:00 would be cut off before the evening end.
(The bot clips itself and squares off early if it ever has less than its full time - `JOB_LIMIT_MINUTES`.)

1. **GitHub token (once):** profile → Settings → Developer settings → Personal access tokens → *Fine-grained* → only this repository
   → Repository permissions → **Actions: Read and write**. Longest expiry; set a renewal reminder. Never paste it anywhere but cron-job.org.
2. **cron-job.org jobs** (time zone **Asia/Kolkata**, Monday-Friday), each a **POST** to
   `https://api.github.com/repos/IvanAjith/Indian_commodities_bot/actions/workflows/bot.yml/dispatches` with body
   `{"ref":"main"}` and headers `Authorization: Bearer <token>`, `Accept: application/vnd.github+json`,
   `X-GitHub-Api-Version: 2022-11-28`, `User-Agent: mcx-bot-timer`, `Content-Type: application/json`:
   - morning: **09:00** (`0 9 * * 1-5`); evening: **17:00** (`0 17 * * 1-5`). The session is chosen from the clock (before 15:00 =
     morning), or pass `{"ref":"main","inputs":{"session":"evening"}}`.
   GitHub answers **204 No Content** when it worked. Extra starts are harmless: only one session runs at a time and a queued extra
   exits at once if its session is over.
3. Optional, same token: weekly review `…/weekly-review.yml/dispatches` Saturdays **11:00**; holiday notice `…/holiday-notice.yml/dispatches` daily **23:45**.

## Limits to know

- Not tick-live: scans take roughly a minute or two. Alerts are for options you place yourself; paper fills assume 1% slippage a side.
- Telegram commands work only while a session is running.
- Angel One may restrict API access by IP; GitHub runners change IP each run. If login fails you get "Bot could not start".
- Holidays: the bot decides from live data whether MCX is trading (so it can never skip a real day because of a wrong entry); the
  23:45 notice reads `market_holidays.json` - refresh it every December from mcxindia.com.
