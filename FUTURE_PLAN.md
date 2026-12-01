# Future plan and upgrade backlog (MCX commodity bot)

Written 30 Nov 2026, when the commodity bot was cloned from the NSE bot and adapted. This file lists what is settled, what to verify
first, and what to build next. Keep **one change per release** so results stay comparable.

## 1. Decisions already made

| Topic | Decision |
|---|---|
| Mode | Paper trading only. The bot never places real orders. |
| Source / hosting | Angel One SmartAPI on GitHub Actions, public repo. |
| Universe | `CRUDEOIL, NATURALGAS, GOLD, SILVER`, plus `GOLDM, SILVERM, CRUDEOILM, NATGASMINI` when options exist (`INCLUDE_MINI_CONTRACTS`). |
| Sessions | Two jobs after the NSE bot's day: evening 15:30-21:25 (hands open trades to) night 21:30-23:25. **Last new alert 21:45, square-off 23:15** (90 minutes to play out); nothing held overnight; leftovers from an earlier day are closed first thing. |
| Sharing with the NSE bot | **Hard requirement: never disturb it.** Shares the Angel One key/login and the Telegram bot/chat, which is safe only because this bot never runs 09:00-15:20 on weekdays (code + workflow guard). Own repo, runners, branch; `MCX_*` secrets are copies. Messages tagged 🛢 MCX; commands use a `com` prefix (`/comtrades`). |
| Scoring (v2, 1 Dec 2026) | Volume vs the usual **by this time of day** (learned from 15-minute candles, capped); OI build-up vs yesterday's last reading (15% threshold; 8% fallback); a call must agree with the 15-minute EMA and VWAP (fails open). No cap on the number of alerts - quality, not quantity (the optional opening-hour cap is off). Watch in the journal: `vol_share`, `vol_ratio_raw`, `oi_change_pct`, `oi_base`, and the silently tracked calls the gate rejected. |
| Intraday engine (1 Dec 2026) | Second, independent source of calls for CRUDEOILM and NATGASMINI only (`intraday.py`, `INTRADAY_*`): five strategies (breakout, pullback, level break, VWAP reclaim, exhaustion fade) on 5/15/60-minute candles, one composite score with the daily trend as a 15% factor (not a gate), per-instrument tuning, vetoes (quiet market, spike, RSI, volume, OI), a plan sized from the current 15-minute range and a 75-minute time stop. Labelled in the alert, `strategy=intraday` in the journal. Review after a week: per strategy win rate / T1 rate, counter-trend vs with-trend, time-stop exits, and the thresholds in `INTRADAY_TUNING`. |
| Trade watch (1 Dec 2026) | Open alerted calls on CRUDEOILM/NATGASMINI are re-judged every minute (`tradewatch.py`): favoring = silent; watch = message with what is awaited and the exit level; exit = advisory + the paper trade closes (MOMEXIT). Review after a week: MOMEXIT vs what the trade would have done (stop/targets), false exits, and the health thresholds. |
| Scanning | Only names that can alert are scanned between full scans (full scan: first + every 20th); 15 s cycle, 10 s open-trade checks. Copper/zinc: `INCLUDE_BASE_METALS` (off) until their cost and liquidity are checked. |
| Plan | Every commodity: 3 lots, 3 targets (+15 / +30 / +50%), stop -18%, stop to cost after T1, to T1 price after T2. |
| Alerts | Score 70+ alert, 65-69.9 heads-up, 60-69.9 silent. Loss cap ₹4,000 and cost cap ₹35,000 per lot. |
| Equity-derived rules | Stretched-RSI penalty and continuation bonus are **off** (one day of NSE stock data). "No alert against the day's move" (0.5%) is **on** but untested here. |
| Learning loop | Rules fixed for the week (`RULES_VERSION`); nightly rule lab; Saturday weekly review; a person approves at most one change a week. |
| Calendar | `market_holidays.json`, supports whole-day and single-session closures. |

## 2. Do this first - verification on a live login (blocking)

1. Run `python diagnose_angelone.py`. Check: MCX `instrumenttype` values (assumed `FUTCOM` / `OPTFUT`), option `symbol` format (assumed to
   end in `CE` / `PE`), the strike scale (auto-detected between ×1 and ×100), the lot sizes, quote fields (`ltp`, `opnInterest`,
   `tradeVolume`), candle counts, and `traded_today()`.
2. Confirm which names really have options (the bot prints names it skips) and how thin the chains are (volume / OI per strike).
3. Run one **test session** after 15:20 (Run workflow with a short `session_end`) and read the Telegram messages and `monitor.log`.
4. Let it run **silently for a week** before acting on any alert.

## 3. Review checkpoints (answer from the journal)

After about 2 and 3 weeks (≈10 and ≈15 trading days): rule-lab candidates out-of-sample; alerted vs silent win rate; win rate by
session and by commodity; entry time bands; whether −18% / +15% fit commodity premiums (only the lab's path replays can say - 4.1);
peak capital in use; paper fills vs real prices at that minute; charges (MCX options STT/CTT, brokerage) vs average profit.

## 4. Backlog

### 4.1 Plan geometry from real paths - M
The journal stores each trade's premium path (~1/min). Replay other targets/stops (+10/−12%, trailing) in the rule lab per commodity;
crude and natural gas are likely to want different numbers than gold and silver.

### 4.2 Intraday signals - L
Direction currently comes from the daily trend. Add 5/15-minute structure, VWAP and opening-range logic per session; the night
session in particular has a different character (US hours).

### 4.3 Event awareness - M
Scheduled drivers: EIA crude and natural-gas storage (Wed / Thu), FOMC, US CPI/NFP, OPEC meetings. Option: a static event calendar that
blocks or flags alerts around them; log the event in the journal so the lab can compare.

### 4.4 Cover the MCX morning (09:00-15:30) - M
Needs its own API key (hence a second static IP) so it can run beside the NSE bot, or a different Angel One login. Then add morning/afternoon
sessions to `SESSIONS` and `bot.yml` and move `NSE_QUIET_WINDOW` out of the way.

### 4.5 Hand-over gap - S
A few minutes at 21:25 have no stop checking. Option: start the night job earlier than the evening job ends (they queue, so this needs one long
job with a different split, or pre-warming the next job).

### 4.6 Realistic fills and charges - M
Use bid/ask depth from `getMarketData` instead of a flat 1% slippage; deduct brokerage and MCX option charges. (Same item as in the
equity bot's plan.)

### 4.7 Better OI - M
OI change is measured from the bot's first reading in the session. Use the exchange's previous-day OI if the quote exposes it.

### 4.8 Real orders - L, far future
Only after weeks of convincing paper results, with SEBI / exchange algo rules (static IP, order limits). GitHub runners cannot do this.

## 5. Maintenance

| When | Task |
|---|---|
| Always | `state/positions.json` on the journal-data branch is the evening-to-night hand-over - do not delete it between the two jobs. |
| Every December | Refresh `market_holidays.json` from mcxindia.com (incl. one-session closures such as Diwali Muhurat). |
| Monthly | Check the instrument master still resolves (new contract months, renamed mini contracts); check Actions minutes. |
| If login fails | Re-check the six secrets; regenerate the Angel One API key / TOTP secret. |
| After any change | `python -m unittest test_mcx_provider`, an offline mock session, then watch the next live session's start message. |
