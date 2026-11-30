# MCX Commodity Options Signal Bot (paper-trading stage)

The commodity version of the NSE F&O options signal bot. It watches **MCX** options on crude oil, natural gas, gold and silver during
market hours, sends a **Telegram alert** when a setup lines up (entry, two or three targets, stoploss, lot size, and the reasons), and
**paper-trades** every signal with a virtual ₹10 lakh account so you can measure whether the rules really work before risking money.

- Runs **free on GitHub Actions** - no server, no laptop. **Three back-to-back sessions** cover the MCX day, and open positions are **carried between sessions - there is no square-off**.
- **Never places real orders.** Alerts are for you to act on by hand; results are simulated.
- The "score" is how many technical conditions lined up, **not** a win probability. The only real accuracy number is the paper-trade
  log (`paper_trades.csv`, the journal) after weeks of sessions.

> **Status: built and tested offline (data layer, carry-over, expiry, isolation), NOT yet run against a live MCX login.** The data layer was written from Angel One's documented
> API and from the NSE version of this bot (which was verified live). Before trusting a session, run `python diagnose_angelone.py`
> once with your credentials (see "First run" below) and fix anything it flags.

---

## Separate from the NSE bot (it must never be disturbed)

This bot shares **nothing** with the NSE trading bot:

| | How it is kept apart |
|---|---|
| Code, runners, schedule | its own repository, its own GitHub runners and its own concurrency group (`mcx-trading-bot`) - no timing interaction at all |
| Data it writes | its own `journal-data` branch **in this repo**; it never reads or writes the NSE repo (the NSE code was only read once, to learn from it) |
| Secrets | only `MCX_*` names (`MCX_ANGELONE_*`, `MCX_TELEGRAM_*`). The code **never reads** the NSE bot's `ANGELONE_*` / `TB_*` names (tested) |
| Telegram | needs its **own bot** from @BotFather - two programs polling one token steal each other's messages and commands. The bot refuses to start if its token equals `TB_TELEGRAM_TOKEN` on the same machine |
| Angel One API key | needs its **own SmartAPI app/key** (Angel One's documented limits are per API key, so a shared key would share a budget); the bot refuses to start if the key equals `ANGELONE_API_KEY` on the same machine |
| API pacing | deliberately gentler than the NSE bot: 1.5 s between calls (NSE: 1.0 s), one candle download at a time, scan every 30 s |

**What code cannot guarantee:** if both bots log in with the **same Angel One client code**, whether a new login logs the other one out (and
whether limits are per key or per client) is Angel One's behaviour, not something this repo can see. Test it safely **on a weekend, with
the NSE bot idle**: `python check_session_isolation.py`. If it says a second login interferes, give the MCX bot a different Angel One login.
Note the MCX sessions log in at about 09:00, 15:00 and 21:00 IST - the 15:00 login falls just before the NSE bot's 15:12 end, which is
why that test matters.

## What is different from the equity bot

| | NSE bot | This bot |
|---|---|---|
| Underlying | stock / index spot | the **futures contract** of the matching month (options on MCX are options on futures) |
| Universe | ~120 F&O stocks + 3 indexes | `CRUDEOIL, NATURALGAS, GOLD, SILVER` (+ mini contracts, see below) |
| Hours | 09:15-15:30 | MCX 09:00-23:30 IST (23:55 in US daylight saving) - covered by **three contiguous sessions** |
| Holidays | NSE list | `market_holidays.json` (MCX often closes only the morning *or* the evening session) |
| Plan | indexes 3 lots / stocks 2 lots; **square-off 15:10** | every commodity: **3 lots, 3 targets; NO square-off** (positions carry on; options close at expiry) |
| Score extras | stretched-RSI penalty, continuation bonus | **off** (they came from one day of NSE stock data); the rule lab tests them |

Everything else - scoring, triggers, trade plan, paper account, journal, nightly rule lab, weekly review, Telegram commands - is the
same machinery.

## Sessions (all times IST) and carrying positions

**There is no square-off.** An open paper position is closed only by its stoploss, its targets, your `/close`, or the option's **expiry**.
GitHub stops a job after 6 hours, so the MCX day is three **contiguous** sessions (`SESSIONS` in `config.py`) and every open position is
watched whenever MCX is open:

| Session | Runs | New alerts until | Ends |
|---|---|---|---|
| **morning** | 09:00 | 14:30 | 14:55 |
| **afternoon** | 15:00 | 20:30 | 20:55 |
| **night** | 21:00 | 22:30 | 23:25 (23:50 in US daylight saving) |

At the end of a session the bot writes every open position (alerted and silent) to `state/positions.json` on this repo's `journal-data`
branch and sends **📦 Carrying open positions**; the next session restores them first (**📦 Carried from the previous session**), so
targets, the moved stoploss and the premium path continue unbroken. If a session crashes, the file is still re-written after every scan.

**What you should know about carrying:**
- **Handover gap:** a few minutes between sessions (login + history load) when no stop is checked. Fills happen at the next price seen,
  like a stop-loss order that gaps.
- **Overnight:** MCX is shut about 23:30-09:00, so a position opened late runs unwatched through that gap and a stop can be gapped
  through. New alerts therefore stop at 22:30 on the night session.
- **Expiry is the only time exit.** On the expiry date a position is closed (level `EXPIRY`, ⏳ message) 20 minutes before the MCX close
  (`EXPIRY_EXIT_MINUTES_BEFORE_CLOSE`); one found after its expiry date is closed at its last known price. Options cannot be carried past
  expiry.
- Telegram `/hold` is not needed (nothing is squared off) and says so.

| Time | What the bot does |
|---|---|
| session start | Logs in, restores carried positions, sends **🟢 Bot started**, pre-loads the daily history |
| +5-10 min | Confirms via live data that MCX is trading; if not (holiday) sends **📅 Market closed** and stands down (carried positions stay saved) |
| until the alert cut-off | Scans continuously; heads-ups, entry alerts, target / stoploss alerts; paper-trades each signal |
| after the cut-off | No new alerts (signals tracked silently); open trades keep being managed |
| session end | **🔚 Session ended** + summary, positions saved and listed, journal saved, **🧪 Nightly learning** note |
| **23:45** | Holiday notice: tells you if tomorrow is a full or partial MCX holiday |
| **Saturday 11:00** | Weekly review of the whole journal sent to Telegram |

Skipped on purpose: nothing during market hours except the handover minutes. To change the split, edit `SESSIONS` and the cron lines in `bot.yml`.

## What the bot scans

`COMMODITY_UNIVERSE = CRUDEOIL, NATURALGAS, GOLD, SILVER`. Options exist on these. Per commodity: the **nearest option expiry**, ATM ±3
strikes (7 calls + 7 puts), priced against the futures contract that expires on or after that option expiry.

**Lot cost is the catch.** Full-size `GOLD` (100 × 10 g) and `SILVER` (30 kg) option lots cost lakhs, so the per-lot caps
(`MAX_COST_PER_LOT` ₹35,000, `MAX_LOSS_PER_LOT` ₹4,000) will skip them on a small account (counted in the daily summary).
With `INCLUDE_MINI_CONTRACTS = True` (default) the bot also checks `GOLDM, SILVERM, CRUDEOILM, NATGASMINI` - skipped automatically
when Angel One lists no options for them. Set it to `False` to scan only the four.

**Price history across contract rolls.** A futures contract lists for only a few months. When the contract that underlies the nearest
option has fewer than 30 daily candles, the nearer contract's candles are stitched in, back-adjusted so there is no calendar-spread
gap. The first days after a roll are the least reliable.

## How a signal is decided

Unchanged from the equity bot. Each commodity gets a 0-100 **score**: 40% momentum (daily RSI > 55 with EMA9 above EMA20 → bullish;
RSI < 45 with EMA9 below EMA20 → bearish), 30% option open-interest buildup that **agrees** with the direction, 20% live volume against
the 20-day average, 10% IV (off, constant).

- **70+** → full **entry alert** (call for bullish, put for bearish); **65-69.9 and rising** → one **👀 heads-up** per commodity per
  session; **60-69.9** → paper-traded silently for learning.
- Named triggers explain why: 20-day breakout/breakdown, support bounce / resistance rejection, EMA trend, two confirming candles,
  volume spike, OI buildup.
- **Capital protection:** a signal is allowed only if the worst-case loss on one lot at the stoploss (incl. slippage) is ≤ ₹4,000 and
  one lot costs ≤ ₹35,000; otherwise a cheaper strike is chosen by reasons (≤ 2 strikes from ATM, delta, liquidity, OI wall) or the
  signal is skipped.
- **No alert against the day's move:** a call while the commodity is > 0.5% below yesterday's close, a put while > 0.5% above.
  *(Inherited from the equity bot's one-day finding - untested on commodities; the lab keeps comparing blocked vs allowed trades.)*
- Repeat alerts on the same commodity: the earlier call must be closed, 30 minutes must pass, at most 3 per commodity per day, and
  after a profit the new call must use a different strike.

## The trade plan (paper account)

- Entry: at-the-money option, 1% slippage each side. **3 lots, 3 targets** - sell one lot at T1 (+15%), T2 (+30%), T3 (+50%).
- Stoploss −18% on all lots; after T1 it moves to cost; after T2 it trails to the T1 price.
- **No square-off**: the trade stays open across sessions until a stop, target, `/close`, or expiry. Open trades are re-priced every 20 seconds between scans.
- **These percentages were tuned on NSE index options.** Crude and natural gas options are more volatile; treat the first weeks as a
  calibration period (the journal stores every trade's premium path so the lab can replay other stop/target shapes).

## Telegram messages and commands

Same formats as the equity bot (🚨 entry alert, 👀 watch only, 🎯 target hits, 🛑 stoploss, 🔒 cost-to-cost, summaries), plus 📦 carry messages and 📅 expiry exits (no ⏰ square-off).
Commands work **only while a session is running**: `/help /status /trades /pnl /summary /add SYMBOL STRIKE CE|PE ENTRY [LOTS] /seen /close` (`/hold` just explains there is no square-off).
Example: `/add CRUDEOIL 5800 CE 120.5`.

## Setup (one time)

1. **Create two things that belong only to this bot** (so the NSE bot is never touched):
   - a **new Telegram bot** with @BotFather (`/newbot`) - do not reuse the NSE bot's token;
   - a **new SmartAPI app** at smartapi.angelone.in → My Apps (its own API key).
2. **Add six repo secrets** in *this* repo (Settings → Secrets and variables → Actions). Type them only into GitHub - never into chat or code.

   | Secret | Where to find it |
   |---|---|
   | `MCX_TELEGRAM_TOKEN` | @BotFather → the **new** bot's API token |
   | `MCX_TELEGRAM_CHAT_ID` | message the new bot, open `https://api.telegram.org/bot<TOKEN>/getUpdates`, copy `"chat":{"id": ...}` |
   | `MCX_ANGELONE_CLIENT_CODE` | your Angel One login ID (the MCX segment must be enabled) |
   | `MCX_ANGELONE_PIN` | your 4-digit trading MPIN |
   | `MCX_ANGELONE_API_KEY` | the **new** SmartAPI app's key |
   | `MCX_ANGELONE_TOTP_SECRET` | smartapi.angelone.in/enable-totp → the long secret next to the QR code (**not** the 6-digit code) |
3. **Weekend, NSE bot idle:** `python check_session_isolation.py` (see "Separate from the NSE bot").
4. **First run - diagnostics.** With the four `MCX_ANGELONE_*` variables set locally: `python diagnose_angelone.py`. It prints the real
   MCX instrument rows, the detected strike scale, quotes, candles and the `traded_today` check. Fix any line marked `FAILED`.
5. **Test session:** Actions → **MCX options signal bot** → Run workflow; choose a session and, for a test, a `session_end` a few
   minutes ahead on a 24-hour clock. You should get "Bot started" then "Session ended".
6. **Holiday notice test:** Actions → **MCX holiday notice** → Run workflow with `today` = the day before a holiday in `market_holidays.json`.
7. Merge to the default branch - GitHub runs scheduled workflows only from there. The `journal-data` branch (journal + carried
   positions) is created automatically by the first run.

Restarting mid-session: cancel the running session, then **Run workflow**. Open positions come back by themselves from the saved state; put commodities that already alerted in `already_alerted` (e.g. `CRUDEOIL,GOLD`).

### Holidays
`market_holidays.json`: weekend dates need no entry. Whole day: `"2026-12-25": "Christmas"`. One session only:
`"2026-08-15": {"reason": "Independence Day", "closed": ["morning"]}`. Copy from mcxindia.com → Circulars → trading holidays each
December. The list is only for the 23:45 notice - the bot itself decides from live data whether MCX is trading, so a wrong entry
can never block a real trading day.

## Reviewing results, journal and learning loop

Unchanged in spirit: every closed trade (silent ones too) is written up in `journal/YYYY-MM-DD.md` / `trades.jsonl` on the
**`journal-data` branch**, with measured "why it worked / didn't" factors. After every session `rule_lab.py` replays candidate rules
on out-of-sample days only and writes `journal/lab/…`; on **Saturdays** `weekly_review.py` sends a digest. The bot **recommends; you
approve** at most one rule change a week, then bump `RULES_VERSION`. Time-of-day analysis is **per session** (minutes since the session
opened / before its alert cut-off), and the review breaks results down by commodity and by session.
Each run also uploads `monitor.log`, `paper_trades.csv`, `trade_results.csv` as Actions artifacts (90 days).

## Settings (`config.py`)

Same names as the equity bot (`ALERT_SCORE`, `STOPLOSS_PCT`, `TARGET_PCT_T1/T2/T3`, `MAX_LOSS_PER_LOT`, `LOTS_PER_TRADE_INDEX`, …), plus
`COMMODITY_UNIVERSE`, `INCLUDE_MINI_CONTRACTS`, `MINI_CONTRACTS`, `SESSIONS`. `STRETCHED_RSI_PENALTY` and `CONTINUATION_BONUS` are 0
(off). Old names such as `INDEX_UNIVERSE` / `LOTS_PER_TRADE_INDEX` are kept deliberately: here "index" means "every commodity".

## Files

`main.py` orchestrator · `angelone_provider.py` MCX data feed · `data_fetcher.py` data shapes + offline mock · `screener.py`,
`triggers.py`, `indicators.py`, `levels.py` scoring · `strategy.py` strike / targets / sizing · `paper_trader.py` virtual account ·
`telegram_notifier.py` messages · `market_calendar.py`, `holiday_notice.py`, `market_holidays.json` holidays · `journal.py`,
`rule_lab.py`, `weekly_review.py`, `save_journal.py`, `rediagnose_journal.py` learning loop · `backtest.py`, `backtest_report.py`
approximate daily-candle backtest · `diagnose_angelone.py` live MCX diagnostic · `test_mcx_provider.py` offline tests ·
`isolation.py` start-up guard against sharing the NSE bot's credentials · `check_session_isolation.py` weekend test · `test_carry.py` tests of carry-over / expiry / isolation · `.github/workflows/` bot (three sessions), holiday notice, weekly review · `FUTURE_PLAN.md`, `GITHUB_ACTIONS_DEPLOY.md`.

## Known limitations

- **Not yet verified live on MCX** - instrument-master field names, the strike scale, quote fields and the `traded_today` check are
  assumptions until `diagnose_angelone.py` has been run. The strike scale is auto-detected, but check it.
- Polling, not streaming; a spike between scans can be missed. Real MCX option spreads can exceed the 1% paper slippage - and
  commodity options are often thinner than NSE index options.
- Direction comes from the **daily** trend plus the live price; the 15-minute trend and levels are information only. Commodities react
  to scheduled global events (EIA, Fed, OPEC); the bot does not know about them.
- OI change is measured against the bot's first reading **of each session** - weak early on.
- Carried positions depend on the `journal-data` branch being pushed at the end of each session; if a run is killed before that, the last per-scan save is lost with the runner and the failure message says so.
- Angel One may restrict API access by IP; GitHub runners have changing IPs. If login fails you get "Bot could not start".
- GitHub's scheduler is best-effort: each session has a backup slot ten minutes later, and an outside timer (cron-job.org →
  `workflow_dispatch`) is more reliable (see `GITHUB_ACTIONS_DEPLOY.md`).
- Do not trade real money from these alerts until weeks of paper results justify it; SEBI/exchange rules for algorithmic orders
  would apply before any automation.

## Run locally (development)

```bash
python3 -m venv venv && source venv/bin/activate && pip install -r requirements.txt
python3 -m unittest test_mcx_provider test_carry -v                    # offline checks: data layer, carry-over, expiry, isolation
python3 main.py --mode watchlist --mock                                # one scan on synthetic data
python3 main.py --mode monitor --paper --mock --session night --max-cycles 3
python3 main.py --mode monitor --paper --broker angelone --session morning   # live (needs the MCX_ANGELONE_* + MCX_TELEGRAM_* variables)
```
