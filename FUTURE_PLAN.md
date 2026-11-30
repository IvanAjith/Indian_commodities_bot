# Future plan and upgrade backlog (MCX commodity bot)

Written 30 Nov 2026, when the commodity bot was cloned from the NSE bot and adapted. This file lists what is settled, what to verify
first, and what to build next. Keep **one change per release** so results stay comparable.

## 1. Decisions already made

| Topic | Decision |
|---|---|
| Mode | Paper trading only. The bot never places real orders. |
| Source / hosting | Angel One SmartAPI on GitHub Actions, public repo. |
| Universe | `CRUDEOIL, NATURALGAS, GOLD, SILVER`, plus `GOLDM, SILVERM, CRUDEOILM, NATGASMINI` when options exist (`INCLUDE_MINI_CONTRACTS`). |
| Sessions | Three contiguous sessions: morning 09:00-14:55, afternoon 15:00-20:55, night 21:00-23:25 (23:50 in US DST). Alerts stop at 14:30 / 20:30 / 22:30. **No square-off**: open positions are saved to `state/positions.json` (journal-data branch) and carried to the next session; only a stop, targets, `/close` or option expiry closes them. |
| Isolation from the NSE bot | **Hard requirement.** Separate repo, runners, concurrency group, branch, `MCX_*` secrets, Telegram bot and SmartAPI key; start-up guard refuses shared credentials; gentler API pacing. Unverifiable from code: whether two logins on one Angel One client interfere - run `check_session_isolation.py` on a weekend. |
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
3. Run one **test session** (Run workflow with a short `session_end`) and read the Telegram messages and `monitor.log`.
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

### 4.4 Handover gaps and overnight risk - M
Sessions hand over with a few minutes' gap, and MCX is shut 23:30-09:00 while positions are carried. Options: shorter login/preload at handover
(pre-warm the next job), an overnight-gap statistic in the journal (entry-to-open slippage vs the stop), and a decision from data on whether
night-session alerts should be allowed to carry overnight at all.

### 4.5 Expiry handling - S
Options are closed on expiry day 20 minutes before the MCX close at the market price. Check with real data how the exchange settles
(auto-exercise of in-the-money options) and whether the exit time should differ per commodity (expiry-day closing times vary).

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
| Always | `state/positions.json` on the journal-data branch holds the open positions - never delete it while trades are open. |
| Every December | Refresh `market_holidays.json` from mcxindia.com (incl. one-session closures such as Diwali Muhurat). |
| Monthly | Check the instrument master still resolves (new contract months, renamed mini contracts); check Actions minutes. |
| If login fails | Re-check the six secrets; regenerate the Angel One API key / TOTP secret. |
| After any change | `python -m unittest test_mcx_provider`, an offline mock session, then watch the next live session's start message. |
