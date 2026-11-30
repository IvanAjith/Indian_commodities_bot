# Running the MCX bot on GitHub Actions (free)

**This bot is completely separate from the NSE trading bot** - own repo, own runners, own `MCX_*` secrets, own Telegram bot, own Angel One
API key, own `journal-data` branch. Nothing here touches the NSE bot (see README, "Separate from the NSE bot").

It runs as scheduled GitHub jobs: **three contiguous sessions every trading day** - morning 09:00-14:55, afternoon 15:00-20:55, night
21:00-23:25 IST (23:50 in US daylight saving). Each logs in, **restores the positions the previous session left open**, scans, sends
alerts, then **saves its open positions for the next session** and ends. **Nothing is squared off.** GitHub stops any job after 6 hours,
which is why the day is split.

## One-time setup (you do this; secrets are never shared in chat)

1. Create what belongs only to this bot: a **new Telegram bot** (@BotFather → `/newbot`) and a **new SmartAPI app** (smartapi.angelone.in → My Apps).
2. Repo **Settings → Secrets and variables → Actions → New repository secret** - add all six:
   `MCX_ANGELONE_API_KEY`, `MCX_ANGELONE_CLIENT_CODE`, `MCX_ANGELONE_PIN`, `MCX_ANGELONE_TOTP_SECRET`, `MCX_TELEGRAM_TOKEN`, `MCX_TELEGRAM_CHAT_ID`.
   The Angel One account needs the **MCX (commodity) segment enabled**.
3. On a weekend, with the NSE bot idle: `python check_session_isolation.py` - tells you whether a second login on the same Angel One client
   knocks the first out. If it does, use a different Angel One login for this bot.
4. **Run `python diagnose_angelone.py` once** with the four `MCX_ANGELONE_*` variables set locally, and fix anything marked `FAILED`
   (the MCX data layer has not yet been run against a live login - see README).
5. Merge to the default branch (GitHub only runs scheduled workflows from there).
6. **Actions → "MCX options signal bot" → Run workflow** to test. Pick a `session` and, for a test, a `session_end` a few minutes ahead (24-hour clock).

## The daily routine (how you know it is healthy)

| IST | What you should see |
|---|---|
| ~09:00 | 🟢 Bot started (morning), plus 📦 "Carried from the previous session" if positions were left open overnight |
| ~09:10 | ✅ First scan done (or 📅 Market closed if MCX did not open) |
| 14:55 | 🔚 Session ended + 📦 "Carrying open positions into the next session" |
| ~15:00 and ~21:00 | 🟢 Bot started (afternoon / night), same pattern; the night session ends about 23:25 |
| 23:45 | holiday notice, only when tomorrow is a full or partial MCX holiday |
| Saturday ~11:00 | 📚 Weekly review |

No "Bot started" within ~10 minutes of a session's start = start it by hand (Run workflow) and check the timer. A failed or cancelled run
sends "MCX bot … session FAILED or was CANCELLED". Each run's `monitor.log`, `paper_trades.csv`, `trade_results.csv` and `state/` are under
**Artifacts** (90 days); the journal, lab reports and **`state/positions.json` (the carried positions)** are on the `journal-data` branch.
Do not edit or delete that file while positions are open.

## Free-minute budget

Three sessions ≈ 5.9 + 5.9 + 2.4 ≈ **14 hours/day** of runner time. A **public** repo has unlimited minutes (code, logs and artifacts
become public; secrets stay hidden). A **private** repo only gets 2,000 free minutes/month: keep the repo **public** (14 hours a day does not fit 2,000 minutes).

## Reliable start: outside timer (cron-job.org) + backup slots

GitHub's scheduler is best-effort (it can start runs hours late or skip them). `bot.yml` has a primary and a backup slot for each session
(09:00 + 09:10, 15:00 + 15:10, 21:00 + 21:10 IST), **and** a free outside timer can call GitHub at the exact minute. Sessions queue one
behind another (concurrency group `mcx-trading-bot`), so a handover never overlaps, and a queued extra exits at once if its session is over.
If a session is late, the open positions simply wait in `state/positions.json`; nothing is lost, only watched later.

1. **GitHub token (once):** profile → Settings → Developer settings → Personal access tokens → *Fine-grained* → only **this** repository
   → Repository permissions → **Actions: Read and write**. Longest expiry; set a renewal reminder. Never paste it anywhere but cron-job.org.
2. **cron-job.org jobs** (time zone **Asia/Kolkata**, Monday-Friday), each a **POST** to
   `https://api.github.com/repos/IvanAjith/Indian_commodities_bot/actions/workflows/bot.yml/dispatches` with body `{"ref":"main"}` and
   headers `Authorization: Bearer <token>`, `Accept: application/vnd.github+json`, `X-GitHub-Api-Version: 2022-11-28`,
   `User-Agent: mcx-bot-timer`, `Content-Type: application/json`, at **09:00**, **15:00** and **21:00**. The session is chosen from the clock.
3. Optional, same token: weekly review `…/weekly-review.yml/dispatches` Saturdays **11:00**; holiday notice `…/holiday-notice.yml/dispatches` daily **23:45**.

## Limits to know

- Not tick-live: scans take roughly a minute or two. Alerts are for options you place yourself; paper fills assume 1% slippage a side.
- Telegram commands work only while a session is running.
- Angel One may restrict API access by IP; GitHub runners change IP each run. If login fails you get "Bot could not start".
- Between sessions there are a few minutes with no stop checking (login + history load), and MCX is shut about 23:30-09:00; a stop can gap.
- Holidays: the bot decides from live data whether MCX is trading (so it can never skip a real day because of a wrong entry); the
  23:45 notice reads `market_holidays.json` - refresh it every December from mcxindia.com.
