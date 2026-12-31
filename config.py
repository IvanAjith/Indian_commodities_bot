"""
config.py
---------
All tunable settings for the bot live here. Change numbers, not logic, when
you want to adjust risk or behaviour.
"""

# ---------------------------------------------------------------------------
# UNIVERSE (MCX commodities)
# ---------------------------------------------------------------------------
# Options on MCX commodities are options on FUTURES contracts. Each name below is the commodity as it appears in Angel One's
# instrument master (exch_seg "MCX"): the bot trades the CE/PE of the nearest option expiry, using the futures contract of the
# matching month as the "spot" price.
#
# Every commodity is treated like an INDEX was in the equity bot (3 lots / 3 targets, repeat alerts allowed under strict rules,
# silent intraday-regime test) - that is why the old setting names (INDEX_UNIVERSE, LOTS_PER_TRADE_INDEX ...) are kept.
COMMODITY_UNIVERSE = ["CRUDEOIL", "NATURALGAS", "GOLD", "SILVER"]

# The full-size GOLD (100 units of 10 g) and SILVER (30 kg) option lots cost lakhs per lot, so the per-lot cost / loss caps below
# will skip them on a small account. The mini contracts below are checked too (skipped automatically when the instrument master
# has no options for them). Set INCLUDE_MINI_CONTRACTS = False to scan only COMMODITY_UNIVERSE.
INCLUDE_MINI_CONTRACTS = True
MINI_CONTRACTS = ["GOLDM", "SILVERM", "CRUDEOILM", "NATGASMINI"]

# Base-metal options exist on Angel One too (COPPER, ZINC; verified in the instrument master). OFF until `python diagnose_angelone.py COPPER ZINC` shows
# their lot cost and liquidity fit your caps - turning them on is cheap because names that cannot alert are skipped between probes (SCAN_ONLY_ALERTABLE).
INCLUDE_BASE_METALS = False
BASE_METAL_CONTRACTS = ["COPPER", "ZINC"]

# Scan only the commodities that CAN alert. Every full-chain scan (the first, then every TWO_STAGE_FULL_EVERY-th) checks all of them; a commodity is
# "alertable" if some strike in its window passes the per-lot cost/loss cap AND the liquidity minimum. The others ("dormant") are skipped on the scans in
# between - fewer API calls, faster cycles, quicker stop/target checks - and are looked at again on the next full scan. A commodity with an open
# trade is always scanned. It can only skip names that were already unable to alert, so no alert is lost.
SCAN_ONLY_ALERTABLE = True

INDEX_UNIVERSE = (COMMODITY_UNIVERSE + (MINI_CONTRACTS if INCLUDE_MINI_CONTRACTS else [])
                  + (BASE_METAL_CONTRACTS if INCLUDE_BASE_METALS else []))   # legacy name used across the code: every scanned commodity (all get the 3-lot / 3-target plan)
STOCK_UNIVERSE = []                   # no stocks in the commodity bot
AUTO_UNIVERSE = False                 # (equity bot feature - not used)
AUTO_UNIVERSE_MAX_STOCKS = 0
BENCHMARK_SYMBOL = None               # the equity bot compared stocks with NIFTY; commodities have no common benchmark

# Angel One's instrument master gives the lot in the exchange's own unit, which is NOT always the unit the premium is quoted in. The bot
# needs "rupees per Rs 1 move of the premium". Verified on the live master (30 Nov 2026): CRUDEOIL 100 bbl, NATURALGAS 1250 mmBtu, SILVER 30 kg
# (quoted per kg), SILVERM 5 kg, CRUDEOILM 10, NATGASMINI 250 are all right as they are - but GOLD is listed as lotsize 1 (a 1 kg lot) while
# its premium is per 10 g (so 100 per Re 1), and GOLDM as lotsize 100 (a 100 g lot) while the premium is per 10 g (so 10). Multiplier x master lot:
LOT_MULTIPLIER = {"GOLD": 100, "GOLDM": 0.1}

# Do not alert on a contract that is not really trading: its price is not a price. Checked on the ATM contract at alert time (verified live:
# the full-size GOLD and SILVER options showed zero volume and zero open interest).
MIN_OPTION_VOLUME = 1000
MIN_OPTION_OI = 1000

# Implied volatility needs one extra API call per symbol. Off by default (see equity bot notes).
FETCH_IV = False

# ---------------------------------------------------------------------------
# SESSIONS - the commodity bot runs only AFTER the NSE bot's day is over
# ---------------------------------------------------------------------------
# The NSE bot owns 09:00-15:15 on weekdays and uses the SAME Angel One key and the SAME Telegram bot, so this bot never runs then
# (NSE_QUIET_WINDOW below is enforced in code, not just by the schedule). The commodity day is:
#
#   evening  15:30 -> 21:25   scanning, alerts, targets / stops
#   night    21:30 -> 23:25   last new alert 21:45, EVERYTHING still open is squared off at 23:15, final summary
#
# GitHub stops a job after 6 hours, so the window is two jobs. At the end of the EVENING session its open positions are saved to
# state/positions.json (journal-data branch of THIS repo) and the night session restores them a few minutes later - a hand-over, not
# a carry-over. The last alert is 90 minutes before the 23:15 square-off so every trade has time to play out; nothing is ever held
# overnight, and a position left over from an earlier day (a night session that never ran) is closed first thing.
#   open: session start | no_alerts_after: last time for a NEW alert | end: the session ends | silent_until: last time for a new
#   silent (learning-only) trade | square_off: close everything still open at this time (None = no square-off in this session)
#   final: True = last session of the day: everything still open when it ends is closed.
SESSIONS = {
    "evening": {"open": "15:30", "check": "15:35", "no_alerts_after": "21:25", "end": "21:25", "silent_until": "21:25",
                "square_off": None, "final": False},
    "night":   {"open": "21:30", "check": "21:35", "no_alerts_after": "21:45", "end": "23:25", "silent_until": "22:00",
                "square_off": "23:15", "final": True},
}
DEFAULT_SESSION = "evening"
OPEN_CHECK_TIME = "15:35"     # wait until this time, then confirm via live data that MCX traded today (set per session)

# The NSE bot's hours. This bot refuses to log in to Angel One (or run) on weekdays inside this window.
NSE_QUIET_WINDOW = ("09:00", "15:20")

# Positions are handed over between the two sessions through this file (journal-data branch of THIS repo, never the NSE bot's repo).
CARRY_POSITIONS = True
STATE_FILE = "state/positions.json"

# Options expire: a position cannot be held past its expiry. On the expiry date it is closed (level "EXPIRY") this many minutes before
# the MCX close at the market price. (The 23:15 square-off normally comes first; this covers unusual cases.)
EXPIRY_EXIT_MINUTES_BEFORE_CLOSE = 20


def _mcx_close():
    """MCX evening close: 23:30 IST normally, 23:55 while US daylight saving time is on. Used only for the expiry exit."""
    try:
        import datetime as _dt
        from zoneinfo import ZoneInfo
        return "23:55" if _dt.datetime.now(ZoneInfo("America/New_York")).dst() else "23:30"
    except Exception:
        return "23:30"


MCX_CLOSE = _mcx_close()

# ---------------------------------------------------------------------------
# Telegram: ONE bot and ONE chat shared with the NSE bot
# ---------------------------------------------------------------------------
# Every message from this bot starts with TELEGRAM_TAG so you can tell it from the NSE bot's. Commands: the NSE bot answers /trades,
# /pnl, ...; this bot answers the SAME words with a "com" prefix: /comtrades, /compnl, /comstatus, /comsummary, /comhelp, /comadd,
# /comclose, /comseen ("/com trades" works too). It ignores the plain forms (it only hints that they belong to the NSE bot) and ignores
# commands older than COMMAND_MAX_AGE_SECONDS (so one typed hours ago cannot fire by surprise when a session starts).
TELEGRAM_TAG = "\U0001F6E2 <b>MCX</b>"
COMMAND_PREFIX = "com"
# True = this bot has its OWN Telegram bot/chat (MCX_TELEGRAM_* secrets point to a chat the NSE bot is not in): the plain commands (/trades, /pnl, /status, /summary,
# /help, /add, /close, /seen) work here, and the help lists only those. The /com... forms keep working too. Set False only if the chat is shared with the NSE bot.
DEDICATED_TELEGRAM = True
COMMAND_MAX_AGE_SECONDS = 300

# ---------------------------------------------------------------------------
# TRADING STYLE (intraday, nearest-expiry options on MCX futures)
# ---------------------------------------------------------------------------
TRADE_STYLE = "INTRADAY"          # this bot is scoped to same-day setups
PREFERRED_EXPIRY = "NEAREST"

# Strike selection relative to spot: 0 = ATM, 1 = one strike OTM, -1 = one ITM
STRIKE_OFFSET = 0

# ---------------------------------------------------------------------------
# SCREENER THRESHOLDS
# ---------------------------------------------------------------------------
MIN_VOLUME_SPIKE_RATIO = 1.5     # today's volume vs 20-day average
RSI_BULLISH_MIN = 55
RSI_BEARISH_MAX = 45
MIN_OI_CHANGE_PCT = 8.0          # % OI change to count as "buildup" when measured from the bot's first reading in the session (fallback)
MIN_OI_CHANGE_PCT_PREV_CLOSE = 15.0   # the same, when measured against YESTERDAY's last reading (a whole day's build-up is bigger than a few hours')
IV_PERCENTILE_LOOKBACK_DAYS = 252

TOP_N_SIGNALS_PER_DAY = 5        # (legacy default used by rank_universe; the real limits are the settings below)
ALERT_SCORE = 70.0               # a Telegram ENTRY ALERT is sent for every signal scoring at least this
SHADOW_TRACK_LOWER_BAND = True   # signals between MIN_SIGNAL_SCORE and ALERT_SCORE send NO alert, but are paper-traded
                                 # silently and written to the journal, so the weekly review can tell whether the
                                 # lower band really is worse (and the alert score can be set from data, not a guess)
NO_ALERTS_AFTER = "21:25"        # no entry alerts or heads-ups from this IST time on: a trade opened later has too little time
                                 # before the 15:10 square-off. Signals after it are tracked silently (journal only).
                                 # None = no cutoff.
MAX_ALERTS_PER_SCAN = 2          # at most this many new alerts per scan, best score first. Others are NOT lost:
                                 # if they still qualify they alert in the next scan, a minute or two later
MAX_ALERTS_PER_DAY = None        # optional hard limit on alerts per day (None = no limit)
MAX_COST_PER_LOT = 35000         # skip signals whose contract costs more than this for ONE lot (the loss cap below is usually the tighter limit)
                                 # (premium x lot size). Matches a small account: Rs1 lakh = ~3 such trades.
                                 # None = no budget filter. Skipped signals are counted in the daily summary.
MIN_SIGNAL_SCORE = 60.0          # floor for any signal at all: 60-69.9 are tracked SILENTLY (journal only; heads-ups still need 65+).
                                 # Lowered from 65 on 26 Nov 2026 so the nightly rule lab can test rules that lift a 61-64 signal into the alert range.
                                  # (old comment follows) quality floor - below this, don't surface it
                                  # at all rather than filling out the count.
                                  # Some days will genuinely have 0-2 signals.
                                  # Raised from 65 -> 70 on 2026-07-08 for fewer,
                                  # more selective signals. NOTE: this is still not
                                  # a win-rate guarantee - a higher score means more
                                  # technical conditions lined up, not a higher
                                  # probability of avoiding the stoploss. Raise
                                  # further if you want fewer (noisier->cleaner)
                                  # ideas; lower it if you want more of them.

WATCHLIST_MIN_SCORE = 65.0       # symbols scoring in [WATCHLIST_MIN_SCORE, ALERT_SCORE)
                                  # get a lighter-weight "building setup, consider
                                  # watching this" alert instead of a full buy signal.
                                  # Raised from 50 -> 60 on 2026-07-08 (buy threshold is
                                  # 70) - a deliberate middle ground: tight enough to cut
                                  # most of the earliest, least-reliable false starts,
                                  # loose enough to still usually give a few real minutes
                                  # of lead time before a signal fires (a band this close
                                  # to the threshold, e.g. 65-68, mostly collapses the
                                  # watchlist and buy alerts into near-simultaneous
                                  # messages, which defeats the point of a heads-up).
                                  # Since scans repeat every MONITOR_INTERVAL_SECONDS,
                                  # something that shows up here now and crosses
                                  # MIN_SIGNAL_SCORE next cycle gives you a natural
                                  # few-minutes' heads up - not a guaranteed/precisely
                                  # timed warning, just how the scan cadence plays out.

WATCHLIST_MAX_PER_SCAN = 3       # cap how many watchlist alerts fire in a single scan
                                  # cycle, highest score first - since the bar for this
                                  # tier is deliberately low, many symbols can qualify
                                  # in the same cycle, and without a cap you'd get a
                                  # burst of separate Telegram messages all at once.
                                  # Candidates bumped by the cap aren't blocked forever -
                                  # they're simply reconsidered on the next scan.

# ---------------------------------------------------------------------------
# RISK / TARGETS / STOPLOSS (on the OPTION PREMIUM, not the underlying)
# ---------------------------------------------------------------------------
# Three staggered profit levels instead of one -- book partial quantity at
# each so you lock in gains progressively rather than all-or-nothing.
TARGET_PCT_T1 = 15.0               # book 40% of the position here
TARGET_PCT_T2 = 30.0               # book another 30% here
TARGET_PCT_T3 = 50.0               # let the last 30% run to here (or SL/time-exit)
# How a trade is built depends on what it is on:
#   INDEXES (NIFTY, BANKNIFTY, FINNIFTY): 3 lots, 3 targets - sell 1 lot at T1, 1 at T2, 1 at T3.
#   STOCKS:                               2 lots, 2 targets - sell 1 lot at T1, 1 at T2, then the trade is done.
# After T1 the stoploss on the rest moves to cost; for index trades, after T2 it trails up to the T1 price.
# (Set a LOTS_* value to None to size by the risk rule below instead.)
LOTS_PER_TRADE_INDEX = 3
TARGETS_INDEX = 3
LOTS_PER_TRADE_STOCK = 2
TARGETS_STOCK = 2
TRAIL_SL_TO_T1_AFTER_T2 = True     # once Target 2 is hit, move the stoploss up to the Target 1 price

TARGET_PCT = TARGET_PCT_T2         # kept for backward compatibility / backtest.py
STOPLOSS_PCT = 18.0                # cut the whole remaining position at -18%
MAX_CAPITAL_PER_TRADE_PCT = 5.0    # % of paper/live capital risked per trade
MAX_TRADES_PER_DAY = 3             # max open paper positions at once (ignored while
                                   # PAPER_TRACK_ALL_SIGNALS is True)
ONE_ALERT_PER_UNDERLYING_PER_DAY = True   # once a stock/index has produced an entry alert today, send NO
                                   # further alert or watch message on it for the rest of the day - whether
                                   # that trade hit its targets, hit the stoploss, or is still open; CE or PE,
                                   # any strike. (Trades you add with /add count as that stock's alert.)
# Second (and later) alerts on the same stock/index the same day - allowed only when ALL of these hold:
#   - the previous call on it is CLOSED (never while it is still open),
#   - the new signal's score is ABOVE REALERT_MIN_SCORE,
#   - if a previous call was a PROFIT (reached Target 1, or closed in the green at the square-off), the new call
#     must be at a DIFFERENT strike from every profitable call that day; after a LOSS the same strike is fine.
# STOCKS get no repeat at all (one alert per stock per day); INDEXES may repeat under the rules below. CE and PE alike.
REALERT_MIN_SCORE = 80.0           # STOCKS: a repeat alert needs a score ABOVE this
REALERT_MAX_PER_DAY = 0            # STOCKS: extra alerts per stock per day. 0 = ONE alert per stock per day, whether it ended in profit or loss
                                   # (Ajith, 26 Nov 2026). None = no limit; N = N extra alerts (each also needs a score above REALERT_MIN_SCORE).
# INDEXES (NIFTY, BANKNIFTY, FINNIFTY) follow their own repeat rule (26 Nov 2026): the normal alert score is enough, but the
# earlier call must be closed AND REALERT_GAP_MINUTES_INDEX minutes must have passed since it closed, and at most
# REALERT_MAX_PER_DAY_INDEX alerts per index per day in total. The strike rule below still applies.
REALERT_MIN_SCORE_INDEX = None     # None = the normal ALERT_SCORE is enough
REALERT_GAP_MINUTES_INDEX = 30
REALERT_MAX_PER_DAY_INDEX = 3
PAPER_TRACK_ALL_SIGNALS = True     # paper-trade EVERY alert the bot sends, so paper_trades.csv
                                   # and /trades match your alerts one-to-one. No cap on open
                                   # positions, and if one lot is bigger than the 5%-risk rule
                                   # allows it is still tracked as 1 lot (marked "oversize").
                                   # Set False for a strict, capital-limited simulation.
FORCE_EXIT_TIME = None             # set per session by apply_session(): 23:15 in the night (final) session, None in the evening session

# How long before FORCE_EXIT_TIME to send an end-of-day check-in for any
# still-open position: current P&L if closed now, plus a reminder that
# auto square-off happens at FORCE_EXIT_TIME unless you reply
# "hold SYMBOL" on Telegram. Holding resets back to the default (auto
# square-off) every new trading day - it's a same-day-only override, not a
# standing instruction to carry positions indefinitely.
EOD_WARNING_MINUTES_BEFORE_CLOSE = 15

# ---------------------------------------------------------------------------
# PAPER TRADING
# ---------------------------------------------------------------------------
ACCOUNT_SIZE = 100000.0           # your real account, used only to show "profit as % of the account" in summaries
PAPER_STARTING_CAPITAL = 1000000.0   # 3 lots of an index option can cost ~Rs1.4 lakh each, so the paper account is Rs10 lakh
PAPER_LOG_FILE = "paper_trades.csv"
JOURNAL_DIR = "journal"                   # per-trade journal: daily markdown + trades.jsonl (see journal.py)
PAPER_RESULTS_FILE = "trade_results.csv"   # one row per CLOSED trade: Plan A (3-lot scale-out) vs Plan B (1 lot sold at T1)
MOVE_SL_TO_COST_AFTER_T1 = True   # once Target 1 is reached, move the stoploss up to the
                                  # entry price ("cost-to-cost") so the rest of the trade
                                  # cannot turn into a big loss. Trade-off: a normal dip
                                  # back to entry now stops you out at ~breakeven instead
                                  # of letting the trade breathe toward T2/T3.
PAPER_SLIPPAGE_PCT = 1.0     # assumed slippage per side (buy above / sell below the
                             # quoted price). Option spreads on MCX can be wider than
                             # this for illiquid strikes, so treat paper results with
                             # this setting as still slightly optimistic.

# ---------------------------------------------------------------------------
# SCHEDULE NOTES
# ---------------------------------------------------------------------------
# MCX hours: about 09:00 - 23:30 IST (23:55 during US daylight saving). See SESSIONS above for how the day is split.
# There is NO live option-chain data at 08:00 -- the exchange is closed.
# Two distinct runs are recommended:
#   08:00  -> PRE-MARKET PREP: previous close technicals + OI buildup +
#             global cues (GIFT Nifty, Dow futures, crude, DXY) -> watchlist
#   09:20  -> LIVE SIGNAL RUN: once live LTP/OI is flowing, confirm bias on
#             the watchlist and emit actual entry/target/SL
PRE_MARKET_RUN_TIME = "08:00"
LIVE_SIGNAL_RUN_TIME = "09:10"

# --mode monitor runs continuously between these two times, then exits for
# the day. It re-scans every MONITOR_INTERVAL_SECONDS and only alerts on
# setups it hasn't already alerted on today (see main.py run_monitor).
# Note: NSE pre-open is 09:00-09:08, continuous matching starts 09:15 - 09:00
# is fine as a "start watching" time, quotes just won't be fully live until 09:15.
MARKET_OPEN_TIME = "15:30"      # per-session values are set by apply_session() below
MARKET_CLOSE_TIME = "21:25"
import os as _os
MONITOR_INTERVAL_SECONDS = int(_os.environ.get("MCX_SCAN_INTERVAL", 30))   # env var overrides (GitHub Actions uses 30) # 3 min between scans - tune against your
                                 # broker's rate limits if you widen the universe
QUICK_CHECK_SECONDS = 10   # between full scans, re-price OPEN trades this often (targets/stoploss alerts within ~20s)
STATUS_POLL_INTERVAL_SECONDS = 15   # how often to check Telegram for a "status" ping

# ---------------------------------------------------------------------------
# TELEGRAM ALERTS
# ---------------------------------------------------------------------------
# As of 2026-07-08, credentials live ONLY in environment variables - NOT in
# this file - since this project now lives in a git repo (even a private
# one shouldn't hold a live bot token in its history). Set these on every
# device you run the bot from (on GitHub Actions: repo Secrets, see GITHUB_ACTIONS_DEPLOY.md):
#   MCX_TELEGRAM_TOKEN   - your (separate, MCX-only) bot's token from @BotFather
#   MCX_TELEGRAM_CHAT_ID - your chat_id (see README "Telegram alerts")
# telegram_notifier._get_credentials() reads these first - config.py's
# values below are just a harmless empty fallback, never the real thing.
TELEGRAM_ENABLED = True
TELEGRAM_BOT_TOKEN = ""   # intentionally blank - set MCX_TELEGRAM_TOKEN instead
TELEGRAM_CHAT_ID = ""     # intentionally blank - set MCX_TELEGRAM_CHAT_ID instead


# ---------------------------------------------------------------------------
# Volume factor (added 26 Nov 2026)
# ---------------------------------------------------------------------------
# The screener compares today's traded volume with the 20-day average. The bot now uses the LIVE traded volume from the
# quote on every scan (before, it used a daily candle cached for 4 hours, which made morning scores too low and caused a
# burst of alerts when the cache refreshed).
# Time-of-day volume (commodity bot, 1 Dec 2026): compare today's volume with what is usual BY THIS TIME OF DAY (learned per commodity from the last VOLUME_PROFILE_DAYS days of 15-minute candles,
# which include the whole MCX day from 09:00) instead of a whole day's average. Without this, a normal day looked weak at 16:00 because only about
# half of it had traded. If the profile cannot be built for a commodity (too few days, no volume), that commodity keeps the plain ratio.
VOLUME_TIME_ADJUST = True
VOLUME_PROFILE_DAYS = 10
VOLUME_PROFILE_MIN_DAYS = 5
# (VOLUME_DAY_PROFILE below is the old static NSE profile - no longer used for the score.)
VOLUME_DAY_PROFILE = [("09:15", 0.00), ("09:30", 0.12), ("10:15", 0.25), ("11:15", 0.38), ("12:15", 0.50),
                      ("13:15", 0.60), ("14:15", 0.72), ("15:00", 0.88), ("15:30", 1.00)]
VOLUME_PROFILE_MIN_SHARE = 0.20    # never divide by less than this share
VOLUME_RATIO_CAP = 3.0             # the adjusted ratio is capped, so a tiny expected share can never inflate a score

# ---------------------------------------------------------------------------
# Reasoned strike choice (added 26 Nov 2026)
# ---------------------------------------------------------------------------
# When the at-the-money contract costs more than MAX_COST_PER_LOT, or a repeat call must use a different strike, the bot
# looks along the option chain (ATM +-3 strikes) and picks the strike by reasons - never "any strike that fits the budget":
#   1. cost per lot <= MAX_COST_PER_LOT;  2. delta (estimated from neighbouring strikes) >= STRIKE_MIN_DELTA;
#   3. the underlying move needed for Target 1 <= STRIKE_MAX_MOVE_ATR_FRAC x the average daily range (ATR);
#   4. enough traded volume and open interest (liquidity);  5. not beyond a big opposing open-interest wall;
#   6. of what passes, the one CLOSEST to the money (highest delta). The alert states the reasons.
# CHEAPER_STRIKE_SHADOW: every over-budget signal is paper-traded SILENTLY at the reasoned strike, so the journal shows whether it works.
# CHEAPER_STRIKE_ALERTS: send real alerts for the reasoned strike (OFF until the journal supports it).
CHEAPER_STRIKE_SHADOW = True
CHEAPER_STRIKE_ALERTS = True    # ON from 26 Nov 2026 (Ajith: do not miss a 70+ signal just because ATM costs over the budget)
STRIKE_MIN_DELTA = 0.25
# Never drift far from the at-the-money trade just to get under the budget (Ajith, 26 Nov 2026): at most STRIKE_MAX_STEPS strikes
# away from ATM, and the contract must still behave like the ATM one (its delta at least STRIKE_MIN_DELTA_VS_ATM of ATM's delta).
# If nothing passes, the signal is skipped - that is intended.
STRIKE_MAX_STEPS = 2
STRIKE_MIN_DELTA_VS_ATM = 0.6
STRIKE_MAX_MOVE_ATR_FRAC = 0.35
STRIKE_MIN_VOLUME = 200
STRIKE_MIN_OI = 1000
STRIKE_OI_WALL_RATIO = 1.5         # an opposing OI "wall" = a strike with at least this x the OI of the candidate

# ---------------------------------------------------------------------------
# Scan speed and timing (added 26 Nov 2026)
# ---------------------------------------------------------------------------
# Most scan time went on downloading option quotes for ~100 symbols every scan (about 90 s per scan, so alerts and heads-ups
# arrived in bursts, minutes after a score crossed its threshold). Two-stage scan: stage 1 prices every symbol (spot + daily
# history, no option chain) and scores it without the option-OI part; stage 2 downloads option chains only for symbols that could
# still reach WATCHLIST_MIN_SCORE once the OI part is added (the OI part can add at most 9 points - see screener.needs_option_chain),
# plus the indexes and anything you hold. The scores of those symbols are identical to a full scan; the rest could not alert
# anyway. Every TWO_STAGE_FULL_EVERY-th scan (and the first of the day) is a full scan.
TWO_STAGE_SCAN = True
TWO_STAGE_FULL_EVERY = 20
# Before 09:20 the bot used to sit idle, then spend ~10 minutes downloading daily history for every symbol during the first scan.
# Now it downloads that history while it waits (from the moment it starts), so the first scan is quick.
PRELOAD_BEFORE_OPEN = True
# Silent tracking (paper trades below 70 or after the cutoff, journal only) stops at this time: a trade opened with a few minutes
# before the 15:10 square-off teaches nothing.
SILENT_TRACK_UNTIL = "21:25"

# ---------------------------------------------------------------------------
# Score changes learned from the 26 Nov 2026 journal (silent winners TCS and HCLTECH vs the rest) - added 26 Nov evening
# ---------------------------------------------------------------------------
# 1. Open interest must AGREE with the trade. A bullish setup earns the OI points only from call build-up / short covering,
#    a bearish setup only from put build-up / long unwinding; build-up in the opposite direction now scores 45 (neutral-low)
#    instead of 80. (26 Nov: stock trades with OI against them won 1 of 7, -Rs 12,452.)
OI_DIRECTION_AWARE = True
# 2. A stretched trend scores lower: a bullish stock with RSI >= STRETCHED_RSI_HIGH (or a bearish one with RSI <= STRETCHED_RSI_LOW)
#    loses STRETCHED_RSI_PENALTY points. Stocks only: indexes trend differently and the sample is one trade.
#    (26 Nov: stretched stock trades won 3 of 12, -Rs 28,190; not stretched won 5 of 9, +Rs 13,606.)
STRETCHED_RSI_PENALTY = 0.0    # was 5.0 in the equity bot (learned from ONE day of NSE stock data) - OFF for commodities; the rule lab tests it as a candidate
STRETCHED_RSI_HIGH = 70
STRETCHED_RSI_LOW = 30
# 3. Continuation bonus: a move of at least CONTINUATION_MIN_MOVE_PCT today IN the trade's direction, with agreeing open-interest
#    build-up and a trend that is not stretched, adds CONTINUATION_BONUS points. (TCS +2.5% and HCLTECH +4.6% both reached Target 1
#    and ran to +21-27%.) Set the penalty/bonus to 0 to switch either off. These come from ONE day of data (21 stock trades): the
#    weekly review checks them from now on, and they must be re-checked at the 11 Dec and 18 Dec checkpoints.
CONTINUATION_BONUS = 0.0       # was 6.0 in the equity bot (same single-day origin) - OFF for commodities; the rule lab tests it as a candidate
CONTINUATION_MIN_MOVE_PCT = 2.0

# ---------------------------------------------------------------------------
# Learning loop (added 26 Nov 2026) - learn every night, change the live rules only at the weekly meeting
# ---------------------------------------------------------------------------
# RULES_VERSION is stamped on every journal row, so the nightly rule lab knows which rules produced each score.
# Change it ONLY when the live scoring rules change (after a weekly-meeting decision).
RULES_VERSION = "mcx-v2-2026-12-01"   # v2: time-of-day volume ratio, day-over-day OI baseline, intraday-agreement gate
# Cap on silent paper trades per day (the lower 60-64.9 band adds trades; this keeps quote traffic bounded).
SILENT_MAX_PER_DAY = 80
# After each session the bot writes a nightly learning report (journal/lab/) and sends a short note to Telegram.
NIGHTLY_LEARNING_TELEGRAM = True

# GitHub stops a hosted job 6 hours (360 min) after it starts - on 27 Nov 2026 the bot started at 09:00 and was cut off at 15:00:39, before the
# 15:10 square-off, so open trades were never closed and no end-of-day summary was sent. The bot now ends ITSELF JOB_LIMIT_MINUTES after it
# starts if that is earlier than SESSION_END, squares everything off 2 minutes before, and says so in the "Bot started" message.
# Start the bot at about 09:15 (cron-job.org timers at 09:15 and 09:25) so the whole session fits: 09:15 + 5h58m = 15:13.
JOB_LIMIT_MINUTES = 358

# ---------------------------------------------------------------------------
# Capital protection (added 27 Nov 2026, Ajith: the advisor's risk is Rs 2,000-4,000 per lot, ours went past Rs 5,000)
# ---------------------------------------------------------------------------
# WORST-CASE loss on ONE lot at the stoploss, INCLUDING the assumed slippage on both sides:
#     cost per lot x (STOPLOSS_PCT + 2 x PAPER_SLIPPAGE_PCT) / 100   must be <= MAX_LOSS_PER_LOT
# With the 18% stop and 1% slippage each side that is about 20% of the cost, so a Rs 4,000 cap means one lot may cost at most about Rs 20,000
# (the Rs 35,000 limit above would allow Rs 7,000 of loss). Signals over the cap get the same treatment as over-budget ones: a cheaper strike
# chosen by reasons if one passes the checks, otherwise skipped (counted in the summary). None = no loss cap.
MAX_LOSS_PER_LOT = 4000

# ---------------------------------------------------------------------------
# No alert against the day's move (added 27 Nov 2026, Ajith's one rule change for the week)
# ---------------------------------------------------------------------------
# A trade that goes against what the stock/index is doing TODAY is not alerted: a call when it is down, a put when it is up, by more than this
# many percent versus yesterday's close (APLAPOLLO put at 12:13 on 27 Nov, premium -30% on the day because the stock was rallying; the daily
# trend alone said "bearish"). The signal is still tracked silently for the journal and the rule lab; no heads-up is sent either.
# None = off. Applies to stocks and indexes. The lab keeps comparing blocked against allowed trades, so it can be undone at a weekly meeting.
BLOCK_AGAINST_DAY_MOVE_PCT = 0.5

# ---------------------------------------------------------------------------
# Silent intraday INDEX regime test (added 27 Nov 2026) - NO alerts, journal and rule lab only
# ---------------------------------------------------------------------------
# The bot's direction comes from the DAILY trend, so it cannot catch an intraday reversal (the advisor's NIFTY 25850 PE on 27 Nov, +20% by 11:21).
# Every REGIME_CHECK_SECONDS the bot reads NIFTY/BANKNIFTY/FINNIFTY: 15-minute EMA9 vs EMA20, price vs the day's VWAP, the day's change, and whether
# price broke the previous day's low/high. BEARISH = EMA9 below EMA20 AND below VWAP AND down REGIME_DAY_CHANGE_PCT or more; BULLISH = the mirror.
# Each reading is logged (journal/regime-<date>.jsonl). When an index turns BEARISH/BULLISH the bot opens a SILENT paper trade (ATM put/call, within the
# budget and loss cap), at most REGIME_MAX_TRADES_PER_INDEX per index per day and none after NO_ALERTS_AFTER. The rule lab compares them with the
# daily-trend index trades; nothing here sends an alert until a weekly meeting decides so.
INDEX_REGIME_SHADOW = True
REGIME_CHECK_SECONDS = 300
REGIME_DAY_CHANGE_PCT = 0.3
REGIME_MAX_TRADES_PER_INDEX = 3


# ---------------------------------------------------------------------------
# Session selection (commodity bot)
# ---------------------------------------------------------------------------
ACTIVE_SESSION = DEFAULT_SESSION
SESSION_END = SESSIONS[DEFAULT_SESSION]["end"]
FINAL_SESSION = SESSIONS[DEFAULT_SESSION].get("final", False)


def apply_session(name: str) -> dict:
    """Make `name` (a key of SESSIONS) the active session: market window, entry cut-off, silent-tracking limit, open check, the
    square-off time (None when the session has none) and whether it is the day's final session. Returns the session dict."""
    global ACTIVE_SESSION, SESSION_END, MARKET_OPEN_TIME, MARKET_CLOSE_TIME, NO_ALERTS_AFTER, SILENT_TRACK_UNTIL
    global OPEN_CHECK_TIME, FORCE_EXIT_TIME, FINAL_SESSION
    if name not in SESSIONS:
        raise ValueError(f"unknown session {name!r}; choose one of {sorted(SESSIONS)}")
    s = SESSIONS[name]
    ACTIVE_SESSION = name
    MARKET_OPEN_TIME, MARKET_CLOSE_TIME = s["open"], s["end"]
    NO_ALERTS_AFTER, SILENT_TRACK_UNTIL = s["no_alerts_after"], s["silent_until"]
    OPEN_CHECK_TIME = s["check"]
    FORCE_EXIT_TIME = s.get("square_off")
    FINAL_SESSION = bool(s.get("final", False))
    SESSION_END = s["end"]
    return s


def session_for_clock(hhmm: str) -> str:
    """Which session a clock time (IST, 'HH:MM') belongs to: the one whose window contains it, else the next one to open
    (after the last session: the first)."""
    for name, s in SESSIONS.items():
        if s["open"] <= hhmm < s["end"]:
            return name
    later = sorted((s["open"], n) for n, s in SESSIONS.items() if s["open"] > hhmm)
    return later[0][1] if later else next(iter(SESSIONS))


def startable_session(hhmm: str, lead_minutes: int = 10):
    """The session that may START at this clock time, or None. A session may start from `lead_minutes` before it opens until it ends - never
    earlier. This is what stops a mis-set timer (say one that fires at 03:00) from starting a bot that would sit idle into the NSE bot's hours."""
    m = lambda t: int(t[:2]) * 60 + int(t[3:])
    now = m(hhmm)
    for name, sess in SESSIONS.items():                       # inside a session's own window first
        if m(sess["open"]) <= now < m(sess["end"]):
            return name
    for name, sess in SESSIONS.items():                       # then the few minutes before one opens
        if m(sess["open"]) - lead_minutes <= now < m(sess["open"]):
            return name
    return None


def day_open() -> str:
    """The first session's open time (the commodity day starts here)."""
    return min(s["open"] for s in SESSIONS.values())


def day_last_cutoff() -> str:
    """The latest time any session still gives a NEW alert."""
    return max(s["no_alerts_after"] for s in SESSIONS.values())


# ---------------------------------------------------------------------------
# Calls must make sense, not just clear the score (added 1 Dec 2026 with the time-of-day volume)
# ---------------------------------------------------------------------------
# 1. The 15-minute trend and the price's side of the day's average (VWAP) must AGREE with the trade (a call needs EMA9 above EMA20 and price above
#    VWAP; a put the reverse). A daily-bearish put while the market is climbing is rejected. Fails OPEN: if the 15-minute data cannot be read, this
#    gate does not block. A rejected call is tracked silently so the journal and the rule lab can see what it would have done.
REQUIRE_INTRADAY_AGREE = True
# 2. OPTIONAL count cap, OFF by default (None): at most EARLY_MAX_ALERTS alerts in the first EARLY_WINDOW_MINUTES of the commodity day, extras tracked
#    silently. Switched off on 1 Dec 2026 at the owner's request: how MANY alerts come does not matter, only that each one is good - a count cap could
#    block a genuinely good call, so quality is judged by the checks above and by the score, not by a quota.
EARLY_WINDOW_MINUTES = 60
EARLY_MAX_ALERTS = None


# ---------------------------------------------------------------------------
# Intraday engine (added 1 Dec 2026; rebuilt the same evening as a multi-strategy engine, see intraday.py)
# ---------------------------------------------------------------------------
# The daily-trend score (the NSE bot's logic) only buys WITH the daily trend, so it cannot catch a move that lasts 20 minutes to an hour. This engine
# watches ONLY the two commodities below on the 5/15/60-minute picture and combines several strategies (momentum breakout, trend pullback, level
# breakout, VWAP reclaim, exhaustion fade) into one score. The daily trend is ONE factor of that score (15%), never a gate: a strong intraday setup can
# score high against it, a weak one cannot ride on it. Alerts are labelled with the strategies that fired and tracked as strategy = "intraday".
INTRADAY_MOMENTUM_ENABLED = True
INTRADAY_SYMBOLS = ["CRUDEOILM", "NATGASMINI"]       # the only names this engine looks at (the full-size contracts are the same markets)
INTRADAY_ALERT_SCORE = 70.0
INTRADAY_MIN_CANDLES_TODAY = 6                       # at least 30 minutes of today's 5-minute candles
INTRADAY_CANDLE_REFRESH_SECONDS = 45                 # 5-minute candles re-read at most this often per commodity (the live price is patched into the last one)
INTRADAY_COUNTER_MIN_TRIGGER = 85                    # a call AGAINST the daily trend needs two strategies firing, or one this strong
INTRADAY_MAX_IMPULSE_ATR = 6.0                       # a breakout entry is "too late" once the 90-minute move is already this many NORMAL ranges (wait for a pullback)
INTRADAY_MAX_SPIKE_ATR = 3.0                         # never chase a blow-off: the last 30 minutes may move at most this many "usual 15-minute ranges"
INTRADAY_MAX_VWAP_ATR = 7.0                          # ... and price stays within this many ranges of the day's average
INTRADAY_RSI_MAX = 82                                # 5-minute RSI limit for the trend strategies (calls: at most this; puts: at least 100 minus this)
# Weights of the composite score (sum 1.0)
INTRADAY_WEIGHTS = {"trigger": 0.40, "alignment": 0.15, "strength": 0.12, "volume": 0.10, "oi": 0.08, "daily": 0.15}
# Tuning per instrument. impulse_atr: the move off the 90-minute extreme, in usual 15-minute ranges, that a breakout needs; min_atr15_pct: below this
# 15-minute range (% of price) the market is too quiet for an option to move; min_room_pct: room to the next daily level below which the score is cut;
# min_volume_ratio: time-of-day volume floor. Starting points from the structure of each market (natural gas swings more per % than crude) - the
# journal records every feature of every call, so these are meant to be re-tuned from data.
INTRADAY_TUNING = {
    "CRUDEOILM":  {"impulse_atr": 1.5, "min_atr15_pct": 0.10, "min_room_pct": 0.35, "min_volume_ratio": 0.8},
    "NATGASMINI": {"impulse_atr": 1.6, "min_atr15_pct": 0.18, "min_room_pct": 0.60, "min_volume_ratio": 0.8},
}
INTRADAY_DEFAULT_TUNING = {"impulse_atr": 1.6, "min_atr15_pct": 0.12, "min_room_pct": 0.50, "min_volume_ratio": 0.8}

# Trade plan for intraday calls: sized from the CURRENT 15-minute range, not the fixed +15/+30/+50% / -18% of the daily-trend calls (an ATM option
# would need a >1% crude move for +15% - far more than a 20-60 minute move gives). Underlying moves (in usual 15-minute ranges) are turned into
# premium % with the option's delta. Stop: the structure is wrong if price goes INTRADAY_PLAN_STOP_ATR against you.
INTRADAY_PLAN_ATR = (1.0, 1.8, 3.0)                  # T1, T2, T3 underlying moves
INTRADAY_PLAN_STOP_ATR = 1.2
INTRADAY_PLAN_T1_MIN_PCT, INTRADAY_PLAN_T1_MAX_PCT = 6.0, 22.0     # keep T1 sensible whatever delta/range say
INTRADAY_PLAN_T2_MAX_PCT, INTRADAY_PLAN_T3_MAX_PCT = 40.0, 70.0    # ... and T2/T3 too: a cheap option with a big range must not get absurd targets
INTRADAY_PLAN_STOP_MIN_PCT, INTRADAY_PLAN_STOP_MAX_PCT = 10.0, 18.0
INTRADAY_DEFAULT_DELTA = 0.5
# TRADE WATCH (tradewatch.py): after a call is given, its open position is re-judged every TRADE_WATCH_INTERVAL_SECONDS on the 5-minute picture. FAVORING = say
# nothing; WATCH = "the move is not as expected", what the bot waits for and the level at which it will say exit; EXIT = exit advisory. With
# TRADE_WATCH_AUTO_EXIT the PAPER position follows the exit advice (level MOMEXIT), so the journal measures how good the advice is. Applies to alerted calls
# on the INTRADAY_SYMBOLS only (silent test trades are never watched or messaged).
TRADE_WATCH_ENABLED = True
TRADE_WATCH_AUTO_EXIT = True
TRADE_WATCH_INTERVAL_SECONDS = 60
TRADE_WATCH_MAX_MESSAGES = 2               # at most this many WATCH messages per trade (the exit advice is separate and always sent)
TRADE_WATCH_FIRST_AFTER_MINUTES = 8        # no WATCH message in the first minutes of a trade: it needs time to work
TRADE_WATCH_PERSIST_MINUTES = 4            # the weak spell must last this long, unbroken, before the first message (ignores a brief wobble)
TRADE_WATCH_REPEAT_MINUTES = 30            # the 2nd message only if the trade is STILL on watch this long after the 1st
TRADE_WATCH_RECOVERY_MESSAGE = False       # no 'back on track' message (it would only add noise)

# A momentum trade that has not reached Target 1 this many minutes after entry is closed at the market (the idea was a move within the hour).
INTRADAY_TIME_STOP_MINUTES = 75            # the old fixed window; now only the fallback (see time_stop_minutes() at the end of this file)
INTRADAY_TIME_STOP_MIN = 60                # the wait before the time stop is a share of the time left until the day's square-off, never under this ...
INTRADAY_TIME_STOP_MAX = 180               # ... and never over this (minutes)
INTRADAY_TIME_STOP_SHARE = 0.45
INTRADAY_TIME_STOP_EXTEND = 30             # at the time stop a still-healthy trade is given this many more minutes, again and again, up to the cap
INTRADAY_TIME_STOP_FLAT_BAND = 0.05        # 'healthy but flat' = the premium within +-5% of entry, price on the right side of VWAP, 5-minute EMAs not against it
INTRADAY_TIME_STOP_NEED_LEFT = 45          # no extension when fewer minutes than this are left before the square-off


# ---- Manual corrections to the paper ledger ---------------------------------------------------------------------------
# A trade whose result the paper account got wrong, entered by hand so /comtrades, /comsummary and the journal show what really happened. Each item
# describes the CLOSED trade and the targets that were really reached (the paper account saw them only by chart evidence, not in a price check).
# `was_pnl` is the profit the ledger had recorded, so the capital is adjusted by the difference exactly once.
PAPER_CORRECTIONS = [
    {"symbol": "CRUDEOILM", "option_type": "CE", "strike": 7950.0, "expiry": "16DEC2026", "opened_at": "2026-12-01T19:42:11", "entry": 320.02,
     "target1": 335.86, "target2": 349.17, "target3": 368.81, "stoploss": 335.86, "lots_total": 3, "lot_size": 10,
     "fills": [("T1", "20:22:00"), ("T2", "20:27:00"), ("T3", "20:38:00")], "was_pnl": 539.0,
     "note": "all 3 targets were reached (the option printed above Target 3 at 368.81 between two price checks); corrected from the chart on 1 Dec"},
]

DAY_SUMMARY_FILE = "day_summary.html"      # written by the night session at its end; rule_lab.py --final sends it together with the day's learning as ONE message


def final_square_off() -> str:
    """The day's last square-off time (e.g. "23:15"): nothing is held after it."""
    times = [s.get("square_off") for s in SESSIONS.values() if s.get("square_off")]
    return max(times) if times else "23:15"


def minutes_to_square_off(when) -> float:
    """Minutes from `when` (a datetime) to the day's square-off."""
    hh, mm = final_square_off().split(":")
    end = when.replace(hour=int(hh), minute=int(mm), second=0, microsecond=0)
    return (end - when).total_seconds() / 60.0


def time_stop_minutes(opened_at) -> float:
    """How long an intraday call may stay open without reaching Target 1 before the time stop: a share of the time left until the square-off when it was
    opened (a trade opened at 16:00 can wait about 3 hours, one opened at 22:00 only 60 minutes), between INTRADAY_TIME_STOP_MIN and _MAX."""
    import datetime as _dt
    if isinstance(opened_at, str):
        opened_at = _dt.datetime.fromisoformat(opened_at)
    left = minutes_to_square_off(opened_at)
    return max(INTRADAY_TIME_STOP_MIN, min(INTRADAY_TIME_STOP_MAX, INTRADAY_TIME_STOP_SHARE * left))

POST_T1_LOOSE_STOP_PCT = 3.0               # follow-up only: after a stop back at cost the option is still watched, and the report says whether T2/T3 came before a drop of this % under entry


# --- CANDIDATE RULES (background only) -----------------------------------------------------------------------------------------------------------------
# Changes suggested by the 12 Dec weekly review. They do NOT touch a single alert or exit: every journal row is only TAGGED with what the candidate rules
# would have done, and every early exit is followed to see what holding on would have paid. The next weekly review compares live vs candidate on the same
# trades. See candidate.py.
CANDIDATE_ENABLED = True
CANDIDATE_VERSION = "cand-v1-2026-12-12"
CANDIDATE_LATEST_ENTRY = "19:00"           # time gate: no new alert at or after this clock time (IST)
CANDIDATE_MIN_ROOM_PCT = 0.4               # room gate: under this much room (%) to the next daily level there is no alert
CANDIDATE_DAILY_MIN_VOLUME = 1.2           # daily-trend breakouts need at least this volume ratio
CANDIDATE_NO_INTRADAY_NATGAS = True        # no intraday-engine alerts on Natural Gas (its daily-trend alerts stay)
CANDIDATE_MOMEXIT_MIN_LOSS_PCT = 7.0       # momentum exit (shallow-loss hold): only fire when the premium is down at least this much ...
CANDIDATE_MOMEXIT_MIN_MINUTES = 30         # ... or the trade has been open at least this long
CANDIDATE_BUILT_ON_UNTIL = "2026-12-11"    # the rules were drawn from trades up to and including this date; later trades are the real (out-of-sample) test

# --- LIVE GATES (from the 14 Dec decision; each has its own switch) --------------------------------------------------------------------------------------
# A signal the gates stop is NOT alerted. It is paper-traded silently and tagged (journal field "live_block"), so the weekly review can see exactly what the
# gates avoided and whether blocking it was right. Set a switch to False to go back to the old behaviour for that gate.
LIVE_GATE_TIME = True                      # no entry alert at or after LIVE_GATE_LATEST_ENTRY (all strategies)
LIVE_GATE_LATEST_ENTRY = "19:00"
LIVE_GATE_ROOM = True                      # no alert with less than LIVE_GATE_MIN_ROOM_PCT % room to the next daily level (when the room is known)
LIVE_GATE_MIN_ROOM_PCT = 0.4
LIVE_GATE_NO_INTRADAY_NATGAS = True        # no intraday-engine alerts on Natural Gas (its daily-trend alerts stay)
LIVE_GATE_FULLSIZE_SILENT = True           # a full-size contract that has a mini twin is tracked silently (the mini call is the one to take)
LIVE_FULLSIZE_TWINS = {"CRUDEOIL": "CRUDEOILM", "NATURALGAS": "NATGASMINI"}
LIVE_FULLSIZE_SCALE = {"CRUDEOIL": 0.1, "NATURALGAS": 0.2}      # full-size P&L x this = the mini twin's size (CRUDEOILM 10 vs 100 units a lot; NATGASMINI 250 vs 1250), for reports

# --- CONFIRMATION SCORE (score v2) ------------------------------------------------------------------------------------------------------------------------
# The daily-trend score (momentum 40% / volume 20% / open interest 30% / IV 10%) ranked winners no better than chance on 1-16 Dec (AUC 0.56). What the
# winners did have in common is how hard the market was ALREADY trending in the trade's direction right now - five things the score never looked at
# (see confirm.py). Each confirmation moves the score; the bonus is added to the daily-trend score only.
SCORE_CONFIRM_RECORD = True        # compute and journal the confirmations and the v2 score for every daily-trend signal (changes nothing live)
SCORE_CONFIRM_LIVE = False         # True = the alert decision uses score + bonus (flip this at the Friday meeting, or earlier on your word)
CONFIRM_POINTS_EACH = 1.6          # points per confirmation above/below CONFIRM_NEUTRAL (2 of 5)
CONFIRM_NEUTRAL = 2
CONFIRM_MAX_BONUS, CONFIRM_MIN_BONUS = 5.0, -4.0
CONFIRM_MIN_EMA_GAP_15M = 0.20     # % - the 15-minute EMA9 is at least this far beyond EMA20 in the trade's direction
CONFIRM_MIN_VWAP_DIST = 0.75       # % - price is at least this far beyond VWAP in the trade's direction
CONFIRM_MIN_DAY_MOVE = 1.40        # % - the day's move so far, in the trade's direction
CONFIRM_MIN_RANGE_POS = 0.80       # price sits in the top (call) / bottom (put) fifth of today's range
CONFIRM_BUILT_ON_UNTIL = "2026-12-16"      # the confirmation score was drawn from trades up to this date; later trades are its real test

# --- BREAKOUT-WITH-ROOM rule (quality.py), decided at the 26 Dec analysis of the 1-24 Dec journal ----------------------------------------------------------------
# A signal qualifies when: room to the next daily level >= QUALITY_MIN_ROOM_PCT, price already beyond YESTERDAY's high (calls) / low (puts), and it is before
# LIVE_GATE_LATEST_ENTRY. In-sample 16 trades, 88% reached Target 1; leave-one-day-out (looser room 0.3) +3.9% to +5.1% per trade vs -2.2% for every signal.
# Every signal is TAGGED with the rule (journal score_parts.quality, both strict and loose room) whatever the switches below say, so it can be reverted or re-tuned.
QUALITY_RECORD = True               # tag every signal with the rule result (background data; no effect on alerts)
QUALITY_GATE_LIVE = True            # an entry alert must satisfy the rule (room + beyond yesterday's extreme); a stopped call is paper-traded silently, tag 'quality_gate'
QUALITY_PROMOTE_LIVE = True         # a Crude/Natgas-mini signal scoring QUALITY_PROMOTE_MIN_SCORE..alert score that satisfies the rule is alerted
QUALITY_REGIME_ALERT_LIVE = True    # a Crude/Natgas-mini trend-day (index regime) reading that satisfies the rule is alerted (these were silent tests before)
QUALITY_SYMBOLS = ("CRUDEOILM", "NATGASMINI")   # promotions and regime alerts only here; the rule did not carry to gold/silver (4 trades, 1 reached Target 1)
QUALITY_MIN_ROOM_PCT = 0.4          # live: room to the next level (the old room gate is 0.4 too)
QUALITY_LOOSE_ROOM_PCT = 0.3        # background variant: what the rule would say with 0.3 (26 trades, +7.5% in-sample vs 16, +8.7% at 0.4)
QUALITY_MIN_BEYOND_PCT = 0.0        # price must be at or beyond yesterday's high/low (in the trade's direction)
QUALITY_PROMOTE_MIN_SCORE = 60.0    # a promoted signal must still score this much
QUALITY_REGIME_SCORE = 70.0         # the score label an alert from a regime reading carries (it has no score of its own)
QUALITY_BUILT_ON_UNTIL = "2026-12-24"   # the rule was drawn from trades up to this date; later trades are its real test

# Package era (reports only - changes nothing live): the day report and weekly review show results "since the package" from this date.
# 28 Dec 2026 = the first session with the live gates + breakout-with-room rule together.
PACKAGE_ERA_FROM = "2026-12-28"
PACKAGE_ERA_NAME = "package"
