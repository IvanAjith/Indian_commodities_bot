# MCX Commodity Options Signal Bot (paper-trading stage)

The commodity version of the NSE F&O options signal bot. It watches **MCX** options on crude oil, natural gas, gold and silver during
market hours, sends a **Telegram alert** when a setup lines up (entry, two or three targets, stoploss, lot size, and the reasons), and
**paper-trades** every signal with a virtual ₹10 lakh account so you can measure whether the rules really work before risking money.

- Runs **free on GitHub Actions** - no server, no laptop. **Two sessions** each trading day (morning and evening).
- **Never places real orders.** Alerts are for you to act on by hand; results are simulated.
- The "score" is how many technical conditions lined up, **not** a win probability. The only real accuracy number is the paper-trade
  log (`paper_trades.csv`, the journal) after weeks of sessions.

> **Status: built and tested offline, NOT yet run against a live MCX login.** The data layer was written from Angel One's documented
> API and from the NSE version of this bot (which was verified live). Before trusting a session, run `python diagnose_angelone.py`
> once with your credentials (see "First run" below) and fix anything it flags.

---

## What is different from the equity bot

| | NSE bot | This bot |
|---|---|---|
| Underlying | stock / index spot | the **futures contract** of the matching month (options on MCX are options on futures) |
| Universe | ~120 F&O stocks + 3 indexes | `CRUDEOIL, NATURALGAS, GOLD, SILVER` (+ mini contracts, see below) |
| Hours | 09:15-15:30 | MCX 09:00-23:30 IST (23:55 in US daylight saving) - covered by **two sessions** |
| Holidays | NSE list | `market_holidays.json` (MCX often closes only the morning *or* the evening session) |
| Plan | indexes 3 lots / stocks 2 lots | every commodity: **3 lots, 3 targets** |
| Score extras | stretched-RSI penalty, continuation bonus | **off** (they came from one day of NSE stock data); the rule lab tests them |

Everything else - scoring, triggers, trade plan, paper account, journal, nightly rule lab, weekly review, Telegram commands - is the
same machinery.

## Sessions (all times IST)

GitHub stops a job 6 hours after it starts, so the long MCX day is split. Defined in `SESSIONS` in `config.py`:

| Session | Runs | New alerts until | Square-off | Ends (summary) |
|---|---|---|---|---|
| **morning** | 09:00 | 13:50 | 14:30 | 14:35 |
| **evening** | 17:00 | 22:00 | 22:50 | 22:55 |

Nothing is carried from one session to the next. **Skipped on purpose:** 14:35-17:00 (quiet lull) and 22:55-23:30 (last illiquid
minutes). The evening session covers the US open and the 20:00 IST EIA crude inventory window, which move crude and natural gas the most.
To add a third session, add an entry to `SESSIONS` (keep it under 6 hours) and a start time in `bot.yml`.

| Time | What the bot does |
|---|---|
| ~09:00 / ~17:00 | Logs in to Angel One, sends **🟢 Bot started**, pre-loads the daily history |
| +10 min | Confirms via live data that MCX traded in this session; if not (holiday) sends **📅 Market closed** and stops |
| until the cut-off | Scans continuously; heads-ups, entry alerts, target / stoploss alerts; paper-trades each signal |
| cut-off → square-off | No new alerts (later signals are tracked silently for the journal); open trades still managed |
| square-off | Every open paper position is closed |
| end | **🔚 Session ended** with the summary; journal saved; **🧪 Nightly learning** note |
| **23:45** | Holiday notice job: tells you if tomorrow is a full or partial MCX holiday |
| **Saturday 11:00** | Weekly review of the whole journal sent to Telegram |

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
- Square-off at the session's square-off time. Open trades are re-priced every 20 seconds between scans.
- **These percentages were tuned on NSE index options.** Crude and natural gas options are more volatile; treat the first weeks as a
  calibration period (the journal stores every trade's premium path so the lab can replay other stop/target shapes).

## Telegram messages and commands

Same formats as the equity bot (🚨 entry alert, 👀 watch only, 🎯 target hits, 🛑 stoploss, 🔒 cost-to-cost, ⏰ square-off, summaries).
Commands work **only while a session is running**: `/help /status /trades /pnl /summary /add SYMBOL STRIKE CE|PE ENTRY [LOTS] /seen /close`.
Example: `/add CRUDEOIL 5800 CE 120.5`.

## Setup (one time)

1. **Add six repo secrets** (Settings → Secrets and variables → Actions). Type them only into GitHub - never into chat or code.

   | Secret | Where to find it |
   |---|---|
   | `TB_TELEGRAM_TOKEN` | Telegram → **@BotFather** → `/newbot` (or `/mybots` → API Token) |
   | `TB_TELEGRAM_CHAT_ID` | message your bot, open `https://api.telegram.org/bot<TOKEN>/getUpdates`, copy `"chat":{"id": ...}` |
   | `ANGELONE_CLIENT_CODE` | your Angel One login ID |
   | `ANGELONE_PIN` | your 4-digit trading MPIN |
   | `ANGELONE_API_KEY` | smartapi.angelone.in → My Apps |
   | `ANGELONE_TOTP_SECRET` | smartapi.angelone.in/enable-totp → the long secret next to the QR code (**not** the 6-digit code) |

   Your Angel One account must have the **commodity (MCX) segment enabled**.
2. **First run - diagnostics.** On a machine with those four `ANGELONE_*` variables set: `python diagnose_angelone.py`. It prints the
   real MCX instrument rows, the detected strike scale, quotes, candles and the `traded_today` check. Fix any line marked `FAILED`.
3. **Test session:** Actions → **MCX options signal bot** → Run workflow; choose a session and, for a test, a `session_end` a few
   minutes ahead on a 24-hour clock. You should get "Bot started" then "Session ended".
4. **Holiday notice test:** Actions → **MCX holiday notice** → Run workflow with `today` = the day before a holiday in `market_holidays.json`.
5. Make sure no other copy of the bot runs with the same Telegram token.
6. Merge to the default branch - GitHub runs scheduled workflows only from there. The `journal-data` branch is created automatically
   by the first run that closes a trade.

Restarting mid-session: cancel the running session, **Run workflow**, and put the commodities that already alerted in `already_alerted`
(e.g. `CRUDEOIL,GOLD`); re-register trades you still hold with `/add`.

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
`.github/workflows/` bot (two sessions), holiday notice, weekly review · `FUTURE_PLAN.md`, `GITHUB_ACTIONS_DEPLOY.md`.

## Known limitations

- **Not yet verified live on MCX** - instrument-master field names, the strike scale, quote fields and the `traded_today` check are
  assumptions until `diagnose_angelone.py` has been run. The strike scale is auto-detected, but check it.
- Polling, not streaming; a spike between scans can be missed. Real MCX option spreads can exceed the 1% paper slippage - and
  commodity options are often thinner than NSE index options.
- Direction comes from the **daily** trend plus the live price; the 15-minute trend and levels are information only. Commodities react
  to scheduled global events (EIA, Fed, OPEC); the bot does not know about them.
- OI change is measured against the bot's first reading **of each session** - weak early on.
- Angel One may restrict API access by IP; GitHub runners have changing IPs. If login fails you get "Bot could not start".
- GitHub's scheduler is best-effort: each session has a backup slot ten minutes later, and an outside timer (cron-job.org →
  `workflow_dispatch`) is more reliable (see `GITHUB_ACTIONS_DEPLOY.md`).
- Do not trade real money from these alerts until weeks of paper results justify it; SEBI/exchange rules for algorithmic orders
  would apply before any automation.

## Run locally (development)

```bash
python3 -m venv venv && source venv/bin/activate && pip install -r requirements.txt
python3 -m unittest test_mcx_provider -v                               # offline checks of the data layer
python3 main.py --mode watchlist --mock                                # one scan on synthetic data
python3 main.py --mode monitor --paper --mock --session evening --max-cycles 3
python3 main.py --mode monitor --paper --broker angelone --session morning   # live (needs the ANGELONE_* + TB_* variables)
```
