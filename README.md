# MCX Commodity Options Signal Bot (paper-trading stage)

The commodity version of the NSE F&O options signal bot. After the Indian market closes, it watches **MCX** options, sends **Telegram alerts**
when a setup lines up (entry, targets, stoploss, lot size, reasons) into the **same Telegram chat as the NSE bot**, and **paper-trades** every
signal with a virtual ₹10 lakh account so you can measure whether the rules work before risking money.

Two sources of calls run side by side, and the journal tells them apart:
1. **The intraday engine** - built for this bot, for the two commodities that fit the budget, **crude oil mini and natural gas mini**. Five strategies on the
   5/15/60-minute picture catch moves of 20 minutes to an hour; the daily trend is one input, not the rule. See "The intraday engine".
2. **The daily-trend score** - the NSE bot's logic: a call only with the daily trend. Slower and more selective.

- Runs **free on GitHub Actions**, in its own repository. **Never places real orders.**
- The "score" is how many technical conditions lined up, **not** a win probability. The only real accuracy number is the paper-trade log (the weekly review
  compares the strategies).
- **Everything is squared off at 23:15** - nothing is held overnight - and **new calls stop at 21:45**, 90 minutes earlier, so every trade
  has time to play out.

> **Status: built and tested offline, NOT yet run against a live MCX login.** The data layer was written from Angel One's documented API
> and the NSE version of this bot (which was verified live). Run `python diagnose_angelone.py` once (after NSE hours) and fix anything it
> flags before trusting a session.

---

## The day (IST, weekdays)

| Time | Who |
|---|---|
| 09:15-15:12 | **The NSE bot only.** This bot refuses to log in, scan or send anything between 09:00 and 15:20 (`NSE_QUIET_WINDOW`, enforced in code and in the workflow). |
| **15:30** | **Evening session starts.** One message: *"The Indian market session is over - it is time for commodities. Commodity (MCX) scanning has started…"*, then continuous scanning |
| 15:30-21:25 | Scanning; 👀 watch-list heads-ups, 🚨 entry alerts, 🎯 targets, 🛑 stoploss |
| 21:25 → 21:30 | Hand-over: open trades are saved (`state/positions.json`, journal-data branch of **this** repo) and the night session picks them up. (GitHub stops a job after 6 hours, so the window is two jobs.) |
| 21:30-21:45 | Night session scans; **21:45 = last time for a new alert** |
| 23:00-23:15 | ⏳ warning for anything still open, then **23:15 square-off** of every open trade at the market price |
| ~23:25 | **🔚 Commodity day ended - everything is squared off** + the day's summary; journal saved; 🧪 nightly learning note |
| 23:45 | Holiday notice (only if tomorrow is a full or partial MCX holiday) |
| Friday 23:50 | Weekly review of the journal (after the night session) |

A position found from an **earlier day** (a night session that never ran) is closed at its last price first thing - nothing is ever carried
overnight. Options also close at **expiry** if that comes first (📅 expiry exit).

**What you give up:** MCX also trades 09:00-15:30; this bot does not cover that (the NSE bot owns those hours and the shared key). If you
later get a second static IP and a second API key, a morning session can be added by editing `SESSIONS` and `bot.yml`.

## Sharing with the NSE bot (it must never be disturbed)

| Shared on purpose | Why it is safe |
|---|---|
| Angel One **API key and login** | The two bots never run at the same time: a run may **start** only between 10 minutes before a session opens and its end (15:20-21:25 and 21:20-23:25 IST), so a mis-set timer firing at an odd hour starts nothing; it also **stops itself** if the NSE bot's hours begin while it runs. It refuses to start on weekdays 09:00-15:20 (code guard `isolation.py` + workflow guard), the NSE bot ends at 15:12. Its next login is the next morning. |
| **Telegram bot and chat** | Both only talk while running; they are never running together. Every message from this bot starts with **🛢 MCX**. Commands use a `com` prefix (below), and the NSE bot silently ignores any command it doesn't know. |

| Kept completely apart | |
|---|---|
| Code, repo, workflows, runners, concurrency group | its own repository; the NSE repo is never read or written (it was only read once, to learn from it) |
| Data written | its own `journal-data` branch in **this** repo |
| Secrets | six `MCX_*` secrets in **this** repo (copies of values; the code never reads the NSE bot's `ANGELONE_*` / `TB_*` names - tested) |
| API pacing | gentler than the NSE bot: 1.5 s between calls (NSE: 1.0 s), one candle download at a time, scan every 30 s |

If you change the Telegram token or the API key later, update **both** repos' secrets.

## Telegram commands

The NSE bot answers `/trades`, `/pnl`, `/status`, …; this bot answers the **same words with a `com` prefix**:

| Indian market | Commodities |
|---|---|
| `/trades` | `/comtrades` |
| `/pnl` | `/compnl` |
| `/status` | `/comstatus` |
| `/summary` | `/comsummary` |
| `/help` | `/comhelp` |
| `/add …` | `/comadd SYMBOL STRIKE CE\|PE ENTRY [LOTS]`, e.g. `/comadd CRUDEOIL 5800 CE 120.5` |
| `/close …` | `/comclose SYMBOL [price]` |
| `/seen …` | `/comseen SYMBOL [SYMBOL ...]` |

`/com trades` (with a space) works too. A plain `/trades` sent while this bot runs gets only a short hint ("that's the Indian-market command… use
`/comtrades`"). Things to know: each bot answers **only while it is running**, so `/com…` works from about 15:30 to 23:25; a command typed
overnight may be read and dropped by the NSE bot at 09:15 (just resend); commands older than 5 minutes are ignored.

## What the bot scans

`CRUDEOIL, NATURALGAS, GOLD, SILVER`. Options on MCX commodities are options on **futures**, so per commodity the bot trades the nearest option
expiry (ATM ±3 strikes) priced against the futures contract expiring on or after it. With `INCLUDE_MINI_CONTRACTS = True` (default) it also
checks `GOLDM, SILVERM, CRUDEOILM, NATGASMINI`, skipped automatically when Angel One lists no options for them.

**Lot cost is the catch.** Full-size GOLD (100 × 10 g) and SILVER (30 kg) option lots cost lakhs, so the per-lot caps (`MAX_COST_PER_LOT`
₹35,000, `MAX_LOSS_PER_LOT` ₹4,000) will skip them on a small account; the mini contracts are the realistic route.

**History across contract rolls:** a futures contract lists for only a few months; when it has fewer than 30 daily candles the nearer
contract's are stitched in (back-adjusted, no calendar-spread gap). The first days after a roll are the least reliable.

## How a signal is decided

Same engine as the NSE bot, with three commodity-specific changes (rules version `mcx-v2`, 1 Dec 2026). Each commodity gets a 0-100 **score**:
40% momentum (daily RSI > 55 with EMA9 above EMA20 → bullish; RSI < 45 with EMA9 below → bearish), 30% option open-interest buildup that **agrees**
with the direction, 20% volume, 10% IV (off, a constant 7 points).

- **Volume is compared with what is usual by this time of day.** The bot runs only from 15:30, but MCX trades from 09:00, so by 16:00 about a fifth of a
  normal day's volume has already traded. At the start of each session it learns, per commodity, from the last ~10 days of 15-minute candles what share
  of a day's volume is usually done by each time, and compares today's volume (which includes the morning) with that. The ratio is capped at 3× and the
  share has a floor, so it cannot inflate a score. If the profile cannot be built for a commodity, that commodity keeps the plain ratio.
- **Open-interest build-up is measured against yesterday's last reading** (saved by the night session in `state/oi_close.json`), so the morning's build-up
  counts, with a 15% threshold (8% when it falls back to the bot's first reading today, as on the first day or for a strike not seen yesterday).
- **Calls must make sense, not just clear the score.** A call also needs the 15-minute picture to agree (call: EMA9 above EMA20 *and* price above the
  day's VWAP; put: the reverse) - it fails open if that data cannot be read. There is no cap on how many alerts come (an optional opening-hour cap exists,
  `EARLY_MAX_ALERTS`, but it is off): what matters is that each one is good. A call that is rejected is tracked silently, so the journal and the rule lab
  show what the rule did.

- **70+** → full entry alert; **65-69.9 and rising** → one 👀 heads-up per commodity; **60-69.9** → paper-traded silently for learning. (This is the
  *daily-trend* source. The *intraday engine* below is a second, independent source of calls.)
- Loss cap ₹4,000 and cost cap ₹35,000 per lot, else a cheaper strike (≤ 2 strikes from ATM) or the signal is skipped.
- No alert against the day's move (> 0.5% against the trade vs yesterday's close) - *inherited from the NSE bot, untested on commodities*.
- Repeat alerts on a commodity: earlier call closed, 30 minutes apart, ≤ 3 per day, a different strike after a profit.
- The NSE bot's stretched-RSI penalty and continuation bonus are **off** (one day of NSE stock data); the rule lab tests them.

## The intraday engine (calls for moves of 20 minutes to an hour)
The daily-trend score (the NSE bot's logic) only buys **with the daily trend**, so it cannot catch a bounce inside a downtrend or any move shorter than a
day - both crude and natural gas were in daily downtrends on 1 Dec, yet moved up for hours. So there is a second, **independent engine** (`intraday.py`) that
watches **only CRUDEOILM and NATGASMINI** on the **5-, 15- and 60-minute** picture and combines several strategies into one score. **The daily trend is one
input (15% of the score), never a gate.** Calls are labelled with the strategies that fired, e.g. "⚡ INTRADAY - Momentum breakout + Level breakout".

**Five strategies**, each run in both directions (the plain-language status of every one is in `/comstatus`):

| Strategy | Fires when |
|---|---|
| **Momentum breakout** | price has moved at least 1.5x the usual 15-minute range off the last 90 minutes' low/high, with the 5/15-minute EMAs and VWAP aligned, and has just broken the last hour's high/low |
| **Trend pullback** | an established intraday trend (15-minute EMAs, ADX 20+, +DI/-DI, VWAP side) dips back to the 5-minute EMA20 or VWAP, RSI cools, and the first bar that resumes the trend appears - "buy the dip in an uptrend" |
| **Level breakout** | a fresh close beyond the previous day's high/low or the last 4 hours' range, on a real bar with a volume surge |
| **VWAP reclaim** | price spent most of the last 90 minutes on one side of VWAP, then closes twice on the other side with the 5-minute EMAs crossed and the 15-minute MACD turning - a trend change |
| **Exhaustion fade** | a stretched move *against* the daily trend (Bollinger/RSI extreme, rejection bar) is faded *with* it: a rally in a daily downtrend becomes a put, a drop in a daily uptrend becomes a call |

**Calls and puts alike.** Every strategy runs in both directions: a rising market gives a **call**, a falling market a **put** (a put is bought and
managed exactly like a call - its premium rises when the market falls). The tests build the upside-down version of every designed market and require the
engine to give the mirrored call with the same strategies and the same score, so the put side cannot silently lag the call side.

**One score (0-100, alert at 70)** = 40% best strategy (+8 for each further one that agrees) + 15% multi-timeframe alignment (5/15/60-minute EMAs, VWAP side
and slope) + 12% trend strength (ADX) + 10% volume (time-of-day adjusted) + 8% open interest + **15% daily trend** (agrees 90 / neutral 55 / against 25), minus
10 when there is little room to the next daily level. A call **against** the daily trend must show more: a bigger breakout, and either two strategies agreeing
or one very strong.

**No chasing.** Moves are judged against the **normal** 15-minute range - the 14 bars *before* the last 90 minutes - not against a range that the move itself
has just inflated (on 1 Dec the first live call was fired at the top of a vertical candle because the plain average had been blown up by that same candle).
A breakout is "too late" once the 90-minute move is already 6x the normal range; a spike of more than 3x in the last 30 minutes, an overextended 5-minute RSI
or a price far from VWAP removes the chasing strategies (breakout, level break, and for spikes the VWAP reclaim) and the engine **waits for a pullback**
instead, because a pullback entry is the one that comes after a pause.

**Vetoes** (no call whatever the score): a market too quiet for an option to move; a blow-off spike in the last 30 minutes; the trend strategies on an extreme
5-minute RSI; volume under the floor; open interest pointing the other way. Then the usual checks (cost cap, liquidity, one open call per commodity, repeat rules).

**Tuned per instrument** (`INTRADAY_TUNING`): natural gas moves more per % than crude, so it has its own breakout size, "too quiet" floor and room-to-level
limit. These are reasoned starting points - **every feature of every call is journalled** (`score_parts`), so they can be re-tuned from data.

**A plan sized for these moves.** The daily-trend calls use a fixed +15/+30/+50% target and -18% stop, which an ATM option would need a >1% crude move to
reach - far more than a 20-60 minute move gives. Intraday calls size their targets and stop from the **current 15-minute range** through the option's delta
(T1 about 1 range, T2 1.8, T3 3; stop 1.2 ranges), clamped to T1 6-22%, T2 at most 40%, T3 at most 70% and stop 10-18% (in practice T1 about +6%, T2 about +10%, T3 about +15-18%, stop -10%), and they have a **time stop**: if Target 1 is not reached within
its time stop, the trade is closed at the market (see "The time stop" below). The alert shows the sizing.

Intraday calls are journalled with `strategy = intraday` and reported separately in the weekly review and the nightly note. A call against the daily trend is
faster and riskier by nature - treat the first weeks as evidence-gathering. All settings are `INTRADAY_*` in `config.py` (`INTRADAY_MOMENTUM_ENABLED = False`
turns the engine off).

## Targets and stops are resting orders (spikes between checks count)
The bot reads prices every 10-15 seconds, and a spike that lasts a few seconds can fall between two reads. On 1 Dec the CRUDEOILM 7950 CE touched about
₹370.7 - above Target 3 (₹368.81) - while the bot only ever saw ₹367.00, so Target 3 was not booked (a real limit order would have filled). Every quote also
carries the option's **day high and day low**; if the day high has risen since the last look, a new high was printed in between, even if the price has since fallen
back. The paper account therefore books **what resting orders would have done**: a target the new high reached fills at **its own price** (a limit order,
no slippage), in order, with the usual stop-to-cost after Target 1 and trail after Target 2; a stop reached by a new low fills at the stop (with slippage).
If one range holds both a stop and a target, the cautious order (the stop) wins. The first sighting only records a baseline, so a high that was already
there before the trade is never counted. No extra API calls are needed. Limits: it relies on the quote's `high`/`low` fields (verify them in
`diagnose_angelone.py` output for an option), and it cannot know the order of events inside one range.

## Trade watch - is the move still favouring an open call?
An alert is only the entry. `tradewatch.py` re-judges every open **alerted** call on crude mini / gas mini once a minute, on the same 5-minute picture the
engine uses, in the direction of the trade (a put is judged on a falling market). It speaks only when something is wrong:

| State | Meaning | What you get |
|---|---|---|
| **✅ Favoring** | momentum is aligned with the trade and the premium is progressing | **nothing** - no noise while a trade works |
| **⚠️ Watch** | the move is not as expected: weak momentum, 5-minute EMAs turned, price back on the wrong side of VWAP, or a large part of the time-stop window gone with little progress | a message saying what is wrong, **what the bot is waiting for** (price back above/below VWAP, or Target 1 by the time stop at HH:MM) and the **level at which it will tell you to exit** (with the approximate premium). **At most 2 per trade**: the first only after the trade is 8 minutes old and the weakness has lasted 4 minutes in a row, the second only if it is still on watch 30 minutes later |
| **🚪 Exit** | the idea has failed | "EXIT ADVISORY - exit to protect capital" with the reason, and the **paper trade is closed at that price** (`MOMEXIT`), so the journal measures the advice |
| **✅ Back on track** | a watched trade recovered | nothing (switchable: `TRADE_WATCH_RECOVERY_MESSAGE`) |

Health (0-100) = 35% trend alignment (5/15/60-minute EMAs, VWAP side and slope) + 30% recent momentum (last 15 minutes and RSI slope, in the trade's
direction) + 35% progress towards Target 1. Exit rules (any one): the market closed on the wrong side of VWAP twice with the 5-minute EMAs flipped and the
premium at least 2% under entry; a peak gain of 5%+ given back by 70%+ with the EMAs flipped; 70% of the time-stop window gone with under a quarter of the way
to Target 1 and health under 45 (no follow-through - the bot does not wait for the time stop); or health under 25 while losing. `/comstatus` lists every open
call with its state and health. Settings: `TRADE_WATCH_*` (`TRADE_WATCH_AUTO_EXIT = False` keeps the advice but leaves the paper trade to its stop/targets).
Silent test trades are never watched or messaged. An early exit also costs: it can close a trade that would have recovered, which is why every one is
journalled - the weekly review will show whether following the advice beats holding.

## Scan only what can alert
Only the names that can pass your caps are scanned between full scans. Every 20th scan (and the first) checks all of them; a commodity is "alertable"
if some strike passes the per-lot cost/loss cap and the liquidity minimum. The others are skipped until the next full scan, which means fewer API calls,
a 15-second cycle and open trades checked every 10 seconds. A name with an open trade is always scanned, and the check only skips names that could not
alert anyway, so no alert is lost (`SCAN_ONLY_ALERTABLE`). Copper and zinc options exist too: set `INCLUDE_BASE_METALS = True` once
`python diagnose_angelone.py COPPER ZINC` shows their lot cost and liquidity fit your caps.

## The trade plan (paper account)

3 lots, 3 targets: sell one lot at T1 (+15%), T2 (+30%), T3 (+50%); stoploss −18% (moves to cost after T1, to the T1 price after T2);
entry at the ATM option with 1% slippage each side; **everything still open is closed at 23:15**. Open trades are re-priced every 20 seconds.
*These percentages were tuned on NSE index options; crude and natural gas are more volatile, so treat the first weeks as calibration* (the
journal stores each trade's premium path so the lab can replay other stops/targets).

## Setup (one time)

**Nothing changes in the NSE repo.** In *this* repo (Settings → Secrets and variables → Actions) add six secrets - **copies** of values the
NSE bot already uses. Type them only into GitHub, never into chat or code.

| Secret here | Value |
|---|---|
| `MCX_TELEGRAM_TOKEN` | the NSE bot's Telegram token (BotFather → `/mybots` → the bot → API Token) |
| `MCX_TELEGRAM_CHAT_ID` | the NSE bot's chat ID |
| `MCX_ANGELONE_API_KEY` | the existing app's API key (smartapi.angelone.in → My Apps, eye icon) |
| `MCX_ANGELONE_CLIENT_CODE`, `MCX_ANGELONE_PIN` | the same login ID and 4-digit PIN |
| `MCX_ANGELONE_TOTP_SECRET` | the same TOTP secret. GitHub secrets cannot be read back, so use your saved copy. **Do not click "Enable TOTP" again** - that creates a new secret and breaks the NSE bot |

The Angel One account needs the **MCX segment enabled**. Then:

1. **After 15:20 or on a weekend:** `python diagnose_angelone.py` (with the four `MCX_ANGELONE_*` variables set). It prints the real MCX
   instrument rows, the detected strike scale, quotes and candles, and refuses to run during the NSE bot's hours. Fix any line marked `FAILED`.
2. Merge to the default branch (GitHub runs scheduled workflows only from there).
3. **Actions → MCX options signal bot → Run workflow** (after 15:20) with `session` and, for a test, a `session_end` a few minutes ahead.
   You should get the 🛢 MCX start message, then a session-ended message.
4. Let it run silently for a week before acting on any alert.

Restarting mid-session: cancel the running job, then Run workflow. Open trades come back from the saved state by themselves.

### Holidays
`market_holidays.json`: weekends need no entry. Whole day: `"2026-12-25": "Christmas"`. One exchange session only:
`"2026-08-15": {"reason": "Independence Day", "closed": ["morning"]}` (MCX's exchange sessions are morning 09:00-17:00 and evening 17:00-23:30).
Copy from mcxindia.com each December. The list drives only the 23:45 notice (and delays the live "did MCX trade?" check to 17:10 on a
morning-only closure); the bot itself decides from live data, so a wrong entry can never block a real trading day.

## Journal and learning loop

Every closed trade (silent ones too) is written up in `journal/YYYY-MM-DD.md` / `trades.jsonl` on the **`journal-data` branch**, with measured
"why it worked / didn't" factors. After each session `rule_lab.py` replays candidate rules on out-of-sample days; on Fridays
`weekly_review.py` sends a digest. The bot **recommends; you approve** at most one rule change a week, then bump `RULES_VERSION`. Time
analysis is in minutes after the commodity day starts (15:30) and before the day's last alert (21:45).

## Settings and files

`config.py`: same names as the NSE bot (`ALERT_SCORE`, `STOPLOSS_PCT`, `MAX_LOSS_PER_LOT`, …) plus `COMMODITY_UNIVERSE`, `INCLUDE_MINI_CONTRACTS`,
`SESSIONS`, `NSE_QUIET_WINDOW`, `TELEGRAM_TAG`, `COMMAND_PREFIX`. Old names like `INDEX_UNIVERSE` / `LOTS_PER_TRADE_INDEX` are kept: here "index" means "every commodity".

`main.py` orchestrator · `angelone_provider.py` MCX feed · `data_fetcher.py` shapes + offline mock · `screener.py`, `triggers.py`,
`indicators.py`, `levels.py` scoring · `strategy.py` · `paper_trader.py` · `telegram_notifier.py` (messages, `/com` routing) · `isolation.py`
NSE-hours guard · `market_calendar.py`, `holiday_notice.py` · `journal.py`, `rule_lab.py`, `weekly_review.py`, `save_journal.py` ·
`diagnose_angelone.py` · tests `test_mcx_provider.py`, `test_carry.py` · `.github/workflows/` (bot, holiday notice, weekly review) ·
`send_commands.py` + `send-commands.yml` (one-click pin-able command list), `FUTURE_PLAN.md`, `GITHUB_ACTIONS_DEPLOY.md`.

## Known limitations

- **Not yet verified live on MCX** (instrument-master fields, strike scale, quote fields, `traded_today`) until `diagnose_angelone.py` has run.
- **Does not cover MCX 09:00-15:30**, and a few minutes at the 21:25 hand-over have no stop checking.
- Polling, not streaming. Real MCX option spreads can exceed the 1% paper slippage; commodity options are often thinner than NSE index options.
- The intraday engine's thresholds are reasoned starting points tested on designed data, not yet on weeks of real crude and gas - expect to re-tune them from the
  journal. Neither source knows about scheduled events (EIA inventories, Fed, OPEC); around them spreads widen and moves can be sudden.
- OI change is measured from the bot's first reading in each session - weak early on.
- If the evening job is killed before pushing the hand-over, its open trades are lost with the runner (the failure message says so).
- Angel One may restrict API access by IP; GitHub runners change IP each run (the NSE bot lives with the same).
- Do not trade real money from these alerts until weeks of paper results justify it.

## Run locally (development)

```bash
python3 -m venv venv && source venv/bin/activate && pip install -r requirements.txt
python3 -m unittest test_mcx_provider test_carry -v
python3 main.py --mode watchlist --mock
python3 main.py --mode monitor --paper --mock --session night --max-cycles 3
python3 main.py --mode monitor --paper --broker angelone --session evening     # live; refuses during 09:00-15:20 on weekdays
```


## Correcting a trade the paper account got wrong

If the chart proves a trade did something the bot did not record (for example all three targets were reached, but a wick between two price checks was missed), the real result is entered in `config.PAPER_CORRECTIONS`. On start-up the paper account then shows that trade as closed with the targets that were really reached, adjusts the paper capital once, and `/comtrades`, `/comsummary` and `/compnl` carry it for the rest of the day. Closed trades of the day are now also handed over in `state/positions.json` (`closed_today`), so a restart no longer makes them vanish from those commands. The journal row is corrected the same way (marked `corrected`).


## Daily learning and the Friday review

There is **one report a day**, sent when the night session ends (about 23:25 IST, a minute or two later because it is assembled after the bot has saved its journal). The evening session sends no summary and no learning message, only the hand-over of open trades. The report holds, in order:

1. the bot's summary: signals, the trade ledger (which targets each call hit), day total, plan comparison, silent tracking and bot health;
2. **What today taught us**, made by `learning.py` from the day's journal rows:
   - alerted and silent calls: how many reached Target 1 / all targets and the result;
   - **silent calls that reached targets**: why each was silent (score under the alert score, after the last-alert time, a regime test, or a gate) and what it had going for it;
   - **why each alerted call did what it did**: what lined up for the winners, and for the others why (stop first, time stop with no follow-through, trailing stop...) with the warning signs measured at entry;
   - **what we learn** and **recommended tuning**, each tied to the number of trades it rests on. Nothing is applied automatically;
3. the rule-lab note, only when a daily-trend call was alerted that day (otherwise it has nothing to say).

If the night session fails, the summary is not sent (the failure alert still is); `/summary` answers on demand. `/summary` and `/status` are unchanged.

The tuning ideas are also written to `journal/lab/recommendations.jsonl`. The **weekly review now runs on Friday at 23:50 IST** (after the night session's journal is saved) and lists each idea with the days it came back, so the Friday decision rests on repeated evidence rather than one day.


## A Telegram bot of its own

With `DEDICATED_TELEGRAM = True` (config.py) the commodity bot has its own Telegram bot and chat (the `MCX_TELEGRAM_*` secrets), so the plain commands work here: `/trades`, `/pnl`, `/status`, `/summary`, `/help`, `/add`, `/close`, `/seen`. The `/com...` forms still answer, and the pinned list shows only the plain ones. Set it to `False` if the chat is ever shared with the NSE bot again, otherwise both bots would answer the same plain command.


## The time stop (it scales with the time left)

An intraday call that has not reached Target 1 is closed at the market when its **time stop** arrives. The wait is no longer a fixed 75 minutes: it is **45% of the time left until the 23:15 square-off when the call was opened, never under 60 and never over 180 minutes** (opened at 16:00: about 3 hours; at 19:30: about 100 minutes; at 21:00 or later: about 60). The alert states the figure for that call.

At the time stop a trade that is **still healthy gets 30 more minutes**, again and again, until 3 hours or until fewer than 45 minutes are left before the square-off. Healthy = the trade watch says *favoring*, or the premium is within ±5% of entry with price on the right side of VWAP and the 5-minute EMAs not against the trade. A weak trade, one the watch has told to exit, or one more than 5% down is still closed on schedule (and the 10% stoploss always applies). Settings: `INTRADAY_TIME_STOP_MIN/MAX/SHARE/EXTEND/FLAT_BAND/NEED_LEFT` in `config.py`.

**Early exits are followed.** After a time stop, a momentum exit, or a stop back at cost after Target 1 (there the question is whether T2/T3 came before a 3% drop under entry: `POST_T1_LOOSE_STOP_PCT`) the bot keeps watching that option for the rest of the day (using the day high/low, so a spike between checks counts) and records whether it later reached Target 1, 2, 3 or its stop. The result goes to `journal/follow.jsonl` and into the day report under "Exited early - what happened next"; if early exits keep turning out wrong, the report recommends a longer window. The weekly review counts how often.

## Candidate rules (background test, nothing live changes)

After the 12 Dec weekly review the following ideas run **in the background only**. They never change an alert, an entry or an exit; they only tag trades and measure outcomes, so the next weekly review can compare live vs candidate on the same trades instead of arguing from a small sample.

| Rule | What it would do |
|---|---|
| time_gate | no alert at or after 19:00 |
| room_gate | no alert with under 0.4% room to the next daily level |
| trend_against | no alert when the 15-minute trend is against the trade |
| volume_floor | daily-trend breakouts need volume of at least 1.2x |
| natgas_intraday | no intraday-engine alerts on Natural Gas (its daily-trend alerts stay) |
| momexit_defer | hold on after a momentum exit when the premium is down under 7% and the trade is under 30 minutes old |

* `candidate.py` holds the rules (pure functions, thresholds in `config.py`, `CANDIDATE_*`); `journal.record_trade` adds a `candidate` tag to each row and the exit rule (E1-E4), its reason and the loss at exit.
* Every early exit (time stop, momentum exit, stop back at cost) is followed afterwards; `follow.jsonl` now also carries `held_pnl` (what holding on would have paid on the live plan, estimated without slippage), `held_vs_actual`, `exit_rule`, `exit_loss_pct` and `candidate_defer`.
* The day report gets two or three lines; the weekly review gets a full table (`candidate_report.py`, also runnable on its own: `python candidate_report.py --journal-dir journal`). Trades up to `CANDIDATE_BUILT_ON_UNTIL` (11 Dec) are what the rules were drawn from and flatter them; only later trades are a real test.
* Turn it off with `CANDIDATE_ENABLED = False`. Decide on promoting any rule at the weekly meeting.

## Live gates (in force from the 15 Dec session)

Decided at the 14 Dec weekly meeting from the 1-11 Dec journal (the three rules that helped in both weeks, plus the full-size duplicate). A signal a gate stops is **not alerted**, but it is paper-traded silently and tagged (`live_block` in the journal row), so the Friday meeting can see exactly what the gates avoided and whether blocking it was right. `livegates.py` holds the rules; thresholds and one on/off switch per gate are in `config.py` (`LIVE_GATE_*`).

| Gate | Stops |
|---|---|
| time_gate | any entry alert at or after 19:00 (`LIVE_GATE_TIME`, `LIVE_GATE_LATEST_ENTRY`) |
| room_gate | under 0.4% room to the next daily level, when the room is known (`LIVE_GATE_ROOM`) |
| natgas_intraday | intraday-engine calls on Natural Gas; Natgas daily-trend alerts stay (`LIVE_GATE_NO_INTRADAY_NATGAS`) |
| fullsize_twin | full-size CRUDEOIL / NATURALGAS alerts that have a mini twin (`LIVE_GATE_FULLSIZE_SILENT`, `LIVE_FULLSIZE_TWINS`) |

Everything else from the background test (trend-against veto, daily-trend volume floor, momentum-exit hold, the held-on follow-up of early exits) keeps being recorded but changes nothing. The day report has a "Live gates" line (what was stopped and what it would have done) and the weekly review has a full table. To go back to the old behaviour, set a switch to `False`.

## Score v2 (confirmation bonus)

The daily-trend score (momentum 40%, volume 20%, open interest 30%, IV 10%) did not separate winners from losers on the 1-16 Dec journal (AUC about 0.56). Five yes/no checks of how hard the market is trending in the trade's direction did (about 0.84, in-sample): 15-minute trend agrees, 15-minute EMA gap is strong, price is beyond VWAP, the day move is strong in the trade's direction, and price is near the day's extreme.

`confirm.py` turns the count into a bonus of `CONFIRM_POINTS_EACH * (count - CONFIRM_NEUTRAL)`, clamped to [`CONFIRM_MIN_BONUS`, `CONFIRM_MAX_BONUS`]. It applies to daily-trend calls only. The alert score of 70 is unchanged.

- **Shadow by default:** `SCORE_CONFIRM_LIVE = False`. The bonus is recorded in `score_parts` (`score_v1`, `score_v2`, `confirm`, `confirm_flags`) and the day report says which silent calls it would have lifted to the alert score.
- **Go live:** set `SCORE_CONFIRM_LIVE = True`. Judge it at the Friday meeting on trades after `CONFIRM_BUILT_ON_UNTIL`.

## Breakout-with-room rule (quality.py)

Decided at the 26 Dec analysis of the 1-24 Dec journal (140 Crude/Natgas trades, every signal paper-traded on the same plan). A signal qualifies when **all** hold: at least `QUALITY_MIN_ROOM_PCT` (0.4%) room to the next daily level in the trade's direction, price already **beyond yesterday's high (calls) / low (puts)**, and it is before the 19:00 cut-off. Taking every signal lost -2.2% per trade; the rule picked 26 trades (room 0.3) with 77% reaching Target 1 (+7.5%, in-sample) and, scored leave-one-day-out, +3.9% to +5.1% per trade. Plan on +2% to +4% per trade, not the in-sample figure.

Live from the next session (each has its own switch in `config.py`):
- `QUALITY_GATE_LIVE` - an entry alert must satisfy the rule; a failing call is paper-traded silently and tagged `quality_gate`.
- `QUALITY_PROMOTE_LIVE` - a Crude/Natgas-mini signal scoring 60-70 that satisfies the rule is alerted.
- `QUALITY_REGIME_ALERT_LIVE` - a Crude/Natgas-mini trend-day (index regime) reading that satisfies the rule is alerted (journal variant `quality_regime`; they were silent tests before).
- Gold/silver are left out of the promotions: the rule did not carry there (4 trades).

Background data (kept whatever the switches say, so it can be reverted or re-tuned): every signal is tagged `score_parts.quality` = `{known, passes (strict room), passes_loose (room >= 0.3), fails, room_pct, beyond_pct, before_cutoff}`. `candidate_report` / the weekly review compare pass vs fail, strict vs loose, and what the rule alerted or stopped, split at `QUALITY_BUILT_ON_UNTIL` (trades before it were used to draw the rule). To revert: set the three switches to `False`.

## Weekly meeting figures (weekly_stats.py)
`python weekly_stats.py --journal-dir <dir with trades.jsonl> [--through YYYY-MM-DD]` prints, for energy (Crude + Natgas minis, each signal once, before charges): day-by-day trades, T1 %, invested, returned, P&L and cumulative P&L for the new package; the same day by day for the old logic and for the real alerts; and week / month-to-date / year-to-date tables with T1 rate, average return per trade, average win and loss, average peak move and average worst dip. Replayed periods are labelled - only live days are a real test. Year-to-date resets on 1 Jan.
