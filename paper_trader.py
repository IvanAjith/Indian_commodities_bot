"""
paper_trader.py
---------------
Virtual order book. No broker order-placement call happens anywhere in this
file - it only reads live LTP and simulates fills/exits so you can validate
the strategy with fake money before risking real capital.

Supports staggered partial exits across T1/T2/T3 (config.TARGET_ALLOCATIONS)
instead of one all-or-nothing target, matching how the signals are framed.

Every fill (partial or full) is appended to a CSV (config.PAPER_LOG_FILE) so
you can review win-rate/drawdown after a few weeks of paper trading.
"""

import csv
import json
import os
import datetime as dt
import time
from dataclasses import dataclass, field, asdict

from strategy import TradeIdea, position_size, plan_for
import config


@dataclass
class Fill:
    symbol: str
    option_type: str
    strike: float
    expiry: str
    level: str          # "T1", "T2", "T3", "SL", "TIME" (23:15 square-off), "TSTOP" (intraday time stop), "MOMEXIT" (trade watch exit), "EXPIRY", "MANUAL"
    lots: int
    price: float
    pnl: float
    at: str
    entry: float = 0.0          # premium at entry - lets you recompute % return per fill
    score: float = 0.0          # screener score AT ENTRY TIME (not re-evaluated later)
    win_probability: float = 0.0  # heuristic estimate at entry time (see strategy.py)
    lot_size: int = 1            # units per lot (pnl = price move x lots x lot_size)
    reasons: str = ""            # semicolon-joined technical triggers that fired at entry -
                                  # the point of these last four fields: enough context per
                                  # row to later analyze WHICH setups/score-bands/reasons
                                  # actually win, not just the overall P&L.


@dataclass
class PaperPosition:
    symbol: str
    option_type: str
    strike: float
    expiry: str
    entry: float
    target1: float
    target2: float
    target3: float
    stoploss: float
    lots_total: int
    opened_at: str
    lots_remaining: int = 0
    lots_by_level: dict = field(default_factory=dict)   # {"T1": n, "T2": n, "T3": n}
    booked_levels: set = field(default_factory=set)
    status: str = "OPEN"        # OPEN, PARTIAL, CLOSED
    fills: list = field(default_factory=list)
    held_over: bool = False     # (unused in the commodity bot - there is no /hold) True = user asked to skip today's auto square-off
                                 # (via the "hold SYMBOL" Telegram command). Resets
                                 # to False at the next day rollover - a same-day-only
                                 # override, not a standing "always carry" instruction.
    score: float = 0.0           # carried over from the TradeIdea that opened this,
                                 # so it can be logged alongside every fill/exit.
    win_probability: float = 0.0
    reasons: list = field(default_factory=list)
    lot_size: int = 1
    n_targets: int = 3           # 3 for indexes, 2 for stocks
    oversize: bool = False       # tracked as 1 lot although it breaks the max-loss rule
    shadow: bool = False         # silent trade below the alert score: tracked for the journal only
    context: dict = field(default_factory=dict)   # market context at entry (journal)
    trough_price: float = 0.0    # lowest premium seen while open
    path: list = field(default_factory=list)   # [["HH:MM:SS", premium], ...] about once a minute while open (journal; lets the lab replay other targets/stops)
    path_last_ts: float = 0.0
    t1_at: str = ""              # when Target 1 was first reached
    t1_price: float = 0.0        # price seen when Target 1 was first reached (for the "sell all at T1" comparison)
    peak_price: float = 0.0      # highest premium seen while the trade was open (to show what was given back)
    t1_alerted: bool = False    # True once the "Target 1 reached" alert has been sent
    seen_high: float = 0.0       # the option's day high / low as last seen: a NEW extreme between two price checks is a spike the checks missed
    seen_low: float = 0.0
    watch_state: str = ""        # trade watch: "", "FAVORING", "WATCH" or "EXIT" (see tradewatch.py)
    watch_health: float = 0.0    # latest health score 0-100
    tstop_extra: float = 0.0     # minutes the time stop has been pushed out because the trade stayed healthy (see _time_stop_extend)
    watch_right_side: bool = False   # latest trade watch reading: price on the right side of VWAP and the 5-minute EMAs not against the trade
    follow: dict = field(default_factory=dict)   # after an EARLY exit (TSTOP / MOMEXIT) the option is still followed: did it reach the targets afterwards?
    watch_msgs: int = 0          # how many WATCH messages this trade has had (capped by config.TRADE_WATCH_MAX_MESSAGES)
    watch_since: float = 0.0     # when the current unbroken WATCH spell began (epoch seconds; 0 = not in a WATCH spell)
    watch_msg_at: float = 0.0    # when the last WATCH message was sent (epoch seconds)
    watch_note: str = ""         # why the trade watch advised an exit (shown in the exit message and the journal)
    watch_rule: str = ""         # which trade-watch exit rule fired (E1..E4); journal only
    last_price: float = 0.0     # latest premium seen (carried between sessions; used to settle a position whose contract has expired)

    def actual_pnl(self, price: float = None) -> float:
        """P&L of the plan actually followed: money booked so far + the open part at `price` (if known)."""
        total = sum(f.pnl for f in self.fills)
        if self.lots_remaining > 0 and price is not None:
            total += (price - self.entry) * self.lots_remaining * self.lot_size
        return round(total, 2)

    def plan_a(self, price: float = None):
        """3-lot scale-out (what the bot follows): (capital invested, amount returned, profit/loss).
        Open lots are valued at `price` if given."""
        invested = self.entry * self.lot_size * self.lots_total
        pnl = self.actual_pnl(price)
        return round(invested, 2), round(invested + pnl, 2), pnl

    def plan_b(self, price: float = None):
        """The alternative: buy just 1 lot and sell it at Target 1. (capital, returned, profit/loss).
        If Target 1 was never reached the lot simply follows the real exit (stoploss / square-off), and
        before any exit it is valued at `price`."""
        lot = self.lot_size
        invested = self.entry * lot
        if self.t1_price > 0:
            exit_price = self.t1_price * (1 - config.PAPER_SLIPPAGE_PCT / 100)
        elif self.fills:
            exit_price = self.fills[0].price          # never reached T1: every lot left together
        elif price is not None:
            exit_price = price
        else:
            exit_price = self.entry
        returned = exit_price * lot
        return round(invested, 2), round(returned, 2), round(returned - invested, 2)

    def __post_init__(self):
        if not self.lots_by_level and self.lots_total == 1:
            # One lot cannot be split into partial exits - take it all at T2.
            self.lots_by_level = {"T1": 0, "T2": 1, "T3": 0}
        if not self.lots_by_level and self.n_targets <= 2:
            t1 = max(round(self.lots_total / 2), 1)       # two targets: about half at T1, the rest at T2
            self.lots_by_level = {"T1": t1, "T2": self.lots_total - t1, "T3": 0}
        if not self.lots_by_level:
            n = self.lots_total
            t1 = round(n / 3)
            t2 = round(n / 3)
            t3 = n - t1 - t2  # remainder soaks up rounding
            self.lots_by_level = {"T1": t1, "T2": t2, "T3": t3}
        if self.lots_remaining == 0:
            self.lots_remaining = self.lots_total


class PaperTradingAccount:
    def __init__(self, starting_capital: float = None, log_file: str = None, on_fill=None, on_t1=None):
        """on_fill, if given, is called as on_fill(position, level, lots, price)
        every time a target/stoploss/time-exit fill happens - main.py wires
        this to send a Telegram message. Kept as an optional callback so
        this module stays notification-agnostic."""
        self.capital = starting_capital or config.PAPER_STARTING_CAPITAL
        self.log_file = log_file or config.PAPER_LOG_FILE
        self.open_positions: list[PaperPosition] = []
        self.shadow_positions: list[PaperPosition] = []   # silent trades (never shown in /trades or the totals)
        self.on_fill = on_fill
        self.on_t1 = on_t1   # on_t1(position, price): called once when Target 1 is first reached
        self._ensure_log_header()
        self._ensure_results_header()

    _RESULT_FIELDS = ["date", "symbol", "option_type", "strike", "expiry", "lot_size", "lots", "entry",
                      "t1_reached", "t1_price", "exit_levels",
                      "a_capital", "a_returned", "a_pnl", "b_capital", "b_returned", "b_pnl", "a_minus_b",
                      "score", "reasons", "opened_at", "closed_at"]

    def _ensure_results_header(self):
        path = config.PAPER_RESULTS_FILE
        if os.path.exists(path) and os.path.getsize(path) > 0:
            with open(path) as f:
                if f.readline().strip().split(",") == self._RESULT_FIELDS:
                    return
            os.rename(path, f"{path}.old_{dt.date.today().isoformat()}.bak")
        with open(path, "w", newline="") as f:
            csv.DictWriter(f, fieldnames=self._RESULT_FIELDS).writeheader()

    def _append_result(self, pos):
        a_cap, a_ret, a_pnl = pos.plan_a()
        b_cap, b_ret, b_pnl = pos.plan_b()
        row = {
            "date": dt.date.today().isoformat(), "symbol": pos.symbol, "option_type": pos.option_type,
            "strike": pos.strike, "expiry": pos.expiry, "lot_size": pos.lot_size, "lots": pos.lots_total,
            "entry": pos.entry, "t1_reached": "yes" if pos.t1_price > 0 else "no", "t1_price": pos.t1_price,
            "exit_levels": "/".join(dict.fromkeys(f.level for f in pos.fills)),
            "a_capital": a_cap, "a_returned": a_ret, "a_pnl": a_pnl,
            "b_capital": b_cap, "b_returned": b_ret, "b_pnl": b_pnl, "a_minus_b": round(a_pnl - b_pnl, 2),
            "score": pos.score, "reasons": "; ".join(pos.reasons), "opened_at": pos.opened_at,
            "closed_at": dt.datetime.now().isoformat(timespec="seconds"),
        }
        try:
            with open(config.PAPER_RESULTS_FILE, "a", newline="") as f:
                csv.DictWriter(f, fieldnames=self._RESULT_FIELDS).writerow(row)
        except Exception as exc:
            print(f"[paper_trader] could not write trade result (not fatal): {exc}")

    def _ensure_log_header(self):
        expected_fields = list(asdict(Fill("", "", 0, "", "", 0, 0, 0, "")).keys())

        if os.path.exists(self.log_file) and os.path.getsize(self.log_file) > 0:
            with open(self.log_file) as f:
                existing_header = f.readline().strip().split(",")
            if existing_header == expected_fields:
                return  # already up to date - leave existing data alone
            # Columns changed (e.g. this update added entry/score/reasons) -
            # archive the old file rather than silently write mismatched
            # columns into it. Your old data isn't lost, just renamed.
            today_str = dt.date.today().isoformat()
            backup_name = f"{self.log_file}.pre_{today_str}.bak"
            suffix = 2
            while os.path.exists(backup_name):
                backup_name = f"{self.log_file}.pre_{today_str}_{suffix}.bak"
                suffix += 1
            os.rename(self.log_file, backup_name)
            print(f"[paper_trader] Trade log columns changed - archived your old log to "
                  f"'{backup_name}' (nothing lost) and started a fresh '{self.log_file}' "
                  f"with the new columns.")

        with open(self.log_file, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=expected_fields)
            writer.writeheader()

    def open_trade(self, idea: TradeIdea, lots: int = None, shadow: bool = False) -> PaperPosition:
        oversize = False
        planned_lots = plan_for(idea.symbol)[0]
        if lots is None and planned_lots:
            lots = int(planned_lots)
            # informational flag: the planned size risks more than the max-loss rule allows
            risk = idea.entry * (config.STOPLOSS_PCT / 100) * idea.lot_size * lots
            oversize = risk > self.capital * config.MAX_CAPITAL_PER_TRADE_PCT / 100
        elif lots is None:
            lots = position_size(self.capital, idea.entry, idea.lot_size)
        if lots <= 0 and config.PAPER_TRACK_ALL_SIGNALS:
            lots, oversize = 1, True
            print(f"[paper] {idea.symbol} {idea.strike:g} {idea.option_type}: one lot is above the "
                  f"{config.MAX_CAPITAL_PER_TRADE_PCT}% risk rule - tracking it as 1 lot anyway (oversize).")
        if lots <= 0:
            print(f"[paper] skipped {idea.symbol} {idea.strike:g} {idea.option_type}: one lot "
                  f"({idea.lot_size} units x Rs{idea.entry:.2f}) is too big for the "
                  f"{config.MAX_CAPITAL_PER_TRADE_PCT}% risk limit on Rs{self.capital:.0f}.")
            return None
        # Realistic fill: you buy at the ask / chase the move, so assume the
        # entry fills slightly ABOVE the signal price (config.PAPER_SLIPPAGE_PCT).
        slip = config.PAPER_SLIPPAGE_PCT / 100
        pos = PaperPosition(
            symbol=idea.symbol,
            option_type=idea.option_type,
            strike=idea.strike,
            expiry=idea.expiry,
            entry=round(idea.entry * (1 + slip), 2),
            target1=idea.target1,
            target2=idea.target2,
            target3=idea.target3,
            stoploss=idea.stoploss,
            lots_total=lots,
            opened_at=dt.datetime.now().isoformat(timespec="seconds"),
            score=idea.score,
            win_probability=idea.win_probability,
            reasons=list(idea.reasons) if idea.reasons else [],
            lot_size=idea.lot_size,
            n_targets=idea.n_targets,
            context=dict(getattr(idea, "context", {}) or {}),
            oversize=oversize,
            shadow=shadow,
        )
        (self.shadow_positions if shadow else self.open_positions).append(pos)
        return pos

    def open_manual(self, symbol: str, option_type: str, strike: float, entry: float, expiry: str,
                    lot_size: int, lots: int = None) -> PaperPosition:
        """Register a trade you took yourself. Uses YOUR entry price as-is (no extra slippage), the
        usual stoploss/targets from config, and tracks it like any other paper trade."""
        if lots is None:
            planned_lots = plan_for(symbol)[0]
            lots = int(planned_lots) if planned_lots else max(position_size(self.capital, entry, lot_size), 1)
        pos = PaperPosition(
            symbol=symbol, option_type=option_type, strike=strike, expiry=expiry, entry=round(entry, 2),
            target1=round(entry * (1 + config.TARGET_PCT_T1 / 100), 2),
            target2=round(entry * (1 + config.TARGET_PCT_T2 / 100), 2),
            target3=round(entry * (1 + config.TARGET_PCT_T3 / 100), 2) if plan_for(symbol)[1] >= 3 else 0.0,
            stoploss=round(entry * (1 - config.STOPLOSS_PCT / 100), 2),
            lots_total=lots, opened_at=dt.datetime.now().isoformat(timespec="seconds"),
            reasons=["manual entry (added via /add)"], lot_size=lot_size, n_targets=plan_for(symbol)[1],
            context={"manual": True},
        )
        self.open_positions.append(pos)
        return pos

    # ---- expiry and stale positions ------------------------------------------------------------------------------------
    @staticmethod
    def parse_expiry(expiry: str):
        """Angel One '19DEC2026' or ISO '2026-12-19' -> date, else None."""
        for fmt in ("%d%b%Y", "%Y-%m-%d"):
            try:
                return dt.datetime.strptime(str(expiry), fmt).date()
            except ValueError:
                continue
        return None

    @staticmethod
    def expiry_exit_clock() -> str:
        """The time on the expiry date from which a position is closed: EXPIRY_EXIT_MINUTES_BEFORE_CLOSE before the MCX close."""
        close = dt.datetime.strptime(getattr(config, "MCX_CLOSE", "23:30"), "%H:%M")
        mins = getattr(config, "EXPIRY_EXIT_MINUTES_BEFORE_CLOSE", 20)
        return (close - dt.timedelta(minutes=mins)).strftime("%H:%M")

    def is_expired(self, pos: PaperPosition, now: dt.datetime = None) -> bool:
        """True once the contract is past its expiry date, or on the expiry date from expiry_exit_clock() onward."""
        now = now or dt.datetime.now()
        e = self.parse_expiry(pos.expiry)
        if e is None:
            return False
        if now.date() > e:
            return True
        return now.date() == e and now.strftime("%H:%M") >= self.expiry_exit_clock()

    def settle_expired_at_last_price(self) -> int:
        """Close every position whose contract has expired (typically found when a new session restores yesterday's state) at its last
        known price, level EXPIRY. Returns how many were closed."""
        n = 0
        for pos in self.open_positions + self.shadow_positions:
            if pos.status == "CLOSED" or pos.lots_remaining <= 0 or not self.is_expired(pos):
                continue
            self._fill(pos, "EXPIRY", pos.lots_remaining, pos.last_price or pos.entry)
            n += 1
        return n

    def close_stale(self, today: dt.date = None) -> int:
        """Close every position that was opened on an EARLIER day at its last known price (level TIME). Nothing is held overnight;
        a position can only be this old if the session that should have squared it off never ran. Returns how many were closed."""
        today = today or dt.date.today()
        n = 0
        for pos in self.open_positions + self.shadow_positions:
            if pos.status == "CLOSED" or pos.lots_remaining <= 0:
                continue
            try:
                opened = dt.datetime.fromisoformat(pos.opened_at).date()
            except (TypeError, ValueError):
                continue
            if opened < today:
                self._fill(pos, "TIME", pos.lots_remaining, pos.last_price or pos.entry)
                n += 1
        return n

    # ---- state handed over between the two sessions -------------------------------------------------------------------- --------------------------------------------------------------------------------
    @staticmethod
    def _pos_to_dict(pos: PaperPosition) -> dict:
        d = asdict(pos)
        d["booked_levels"] = sorted(pos.booked_levels)
        return d

    @staticmethod
    def _pos_from_dict(d: dict) -> PaperPosition:
        d = dict(d)
        fills = [Fill(**f) for f in d.pop("fills", [])]
        booked = set(d.pop("booked_levels", []))
        valid = set(PaperPosition.__dataclass_fields__)
        pos = PaperPosition(**{k: v for k, v in d.items() if k in valid})
        pos.fills, pos.booked_levels = fills, booked
        return pos

    def save_state(self, path: str = None) -> int:
        """Write every position that is still open or partial (alerted and silent) plus the paper capital, atomically. Returns the
        number of positions saved. Closed positions are not carried: they are already in the CSV logs and the journal."""
        path = path or config.STATE_FILE
        live = [p for p in self.open_positions + self.shadow_positions if p.status != "CLOSED" and p.lots_remaining > 0]
        today = dt.date.today().isoformat()
        done = [p for p in self.open_positions if p.status == "CLOSED" and not p.shadow and str(p.opened_at)[:10] == today]
        payload = {"saved_at": dt.datetime.now().isoformat(timespec="seconds"), "capital": self.capital,
                   "positions": [self._pos_to_dict(p) for p in live],
                   "closed_today": [self._pos_to_dict(p) for p in done]}
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w") as fh:
            json.dump(payload, fh)
        os.replace(tmp, path)
        return len(live)

    def load_state(self, path: str = None) -> int:
        """Restore positions saved by a previous session. Returns how many were restored (0 if there is no file or it is unreadable -
        never fatal)."""
        path = path or config.STATE_FILE
        if not os.path.exists(path):
            return 0
        try:
            with open(path) as fh:
                payload = json.load(fh)
            restored = [self._pos_from_dict(d) for d in payload.get("positions", [])]
            today = dt.date.today().isoformat()
            restored += [q for q in (self._pos_from_dict(d) for d in payload.get("closed_today", [])) if str(q.opened_at)[:10] == today]
        except Exception as exc:
            print(f"[paper] could not read {path} ({exc}) - starting with no carried positions")
            return 0
        known = {(p.symbol, p.option_type, p.strike, p.expiry, p.opened_at) for p in self.open_positions + self.shadow_positions}
        n = 0
        for p in restored:
            if (p.symbol, p.option_type, p.strike, p.expiry, p.opened_at) in known:
                continue
            (self.shadow_positions if p.shadow else self.open_positions).append(p)
            n += 1
        if payload.get("capital"):
            self.capital = float(payload["capital"])
        self.apply_corrections()
        return n

    def apply_corrections(self) -> int:
        """Put the manual corrections of config.PAPER_CORRECTIONS (today's date only) into the ledger: the trade is shown as closed with the targets that
        were really reached, and the capital is adjusted once by the difference. Returns how many were applied now."""
        today = dt.date.today().isoformat()
        n = 0
        for c in getattr(config, "PAPER_CORRECTIONS", []):
            if str(c["opened_at"])[:10] != today:
                continue
            key = (c["symbol"], c["option_type"], c["strike"], c["expiry"], c["opened_at"])
            have = next((p for p in self.open_positions if (p.symbol, p.option_type, p.strike, p.expiry, p.opened_at) == key), None)
            if have is not None and have.context.get("corrected"):
                continue                                              # already carried over in a corrected form
            lots_by = {"T1": 0, "T2": 0, "T3": 0}
            fills = []
            for level, clock in c["fills"]:
                lots_by[level] = 1
                price = c[{"T1": "target1", "T2": "target2", "T3": "target3"}[level]]
                fills.append(Fill(c["symbol"], c["option_type"], c["strike"], c["expiry"], level, 1, price,
                                  round((price - c["entry"]) * c["lot_size"], 2), f"{today}T{clock}", entry=c["entry"], lot_size=c["lot_size"]))
            pos = have or PaperPosition(c["symbol"], c["option_type"], c["strike"], c["expiry"], c["entry"], c["target1"], c["target2"], c["target3"],
                                        c["stoploss"], c["lots_total"], c["opened_at"], lot_size=c["lot_size"])
            old = pos.actual_pnl() if have is not None else c["was_pnl"]
            pos.lots_by_level, pos.fills, pos.booked_levels = lots_by, fills, {f.level for f in fills}
            pos.lots_remaining, pos.status, pos.t1_alerted = 0, "CLOSED", True
            pos.t1_at, pos.t1_price = f"{today}T{c['fills'][0][1]}", c["target1"]
            pos.peak_price = max(pos.peak_price, c["target3"])
            pos.watch_note = c["note"]
            pos.context = dict(pos.context, corrected=True, correction_note=c["note"])
            if have is None:
                self.open_positions.append(pos)
            self.capital += round(sum(f.pnl for f in fills) - old, 2)
            n += 1
        return n

    def mark_to_market(self, symbol: str, option_type: str, strike: float, current_ltp: float):
        """Call this repeatedly (e.g. every 1-5 min during market hours) with
        fresh LTP for each open leg to book partial targets / stoploss / the
        end-of-day time exit."""
        now = dt.datetime.now()
        force_exit = bool(config.FORCE_EXIT_TIME) and now.strftime("%H:%M") >= config.FORCE_EXIT_TIME

        for pos in self.open_positions + self.shadow_positions:
            if pos.status == "CLOSED" or pos.lots_remaining <= 0:
                continue
            if not (pos.symbol == symbol and pos.option_type == option_type and pos.strike == strike):
                continue

            if time.time() - pos.path_last_ts >= 60 and len(pos.path) < 450:
                pos.path.append([now.strftime("%H:%M:%S"), round(float(current_ltp), 2)])
                pos.path_last_ts = time.time()
            pos.last_price = float(current_ltp)
            pos.peak_price = max(pos.peak_price, current_ltp)
            pos.trough_price = current_ltp if pos.trough_price <= 0 else min(pos.trough_price, current_ltp)

            # Full stoploss on the remaining quantity takes priority.
            if current_ltp <= pos.stoploss:
                self._fill(pos, "SL", pos.lots_remaining, current_ltp)
                continue

            # Target 1 reached: alert once (even for single-lot trades, which have no
            # partial exit at T1), and optionally lock the stop at cost-to-cost.
            if not pos.t1_alerted and current_ltp >= pos.target1:
                pos.t1_alerted = True
                pos.t1_price = current_ltp
                pos.t1_at = dt.datetime.now().isoformat(timespec="seconds")
                if config.MOVE_SL_TO_COST_AFTER_T1:
                    pos.stoploss = max(pos.stoploss, pos.entry)
                if self.on_t1 and not pos.shadow:
                    try:
                        self.on_t1(pos, current_ltp)
                    except Exception as exc:
                        print(f"[paper_trader] on_t1 callback failed (not fatal): {exc}")

            levels = (("T1", pos.target1), ("T2", pos.target2), ("T3", pos.target3))[:pos.n_targets]
            for level, target_price in levels:
                if level in pos.booked_levels:
                    continue
                if current_ltp >= target_price:
                    lots_here = min(pos.lots_by_level.get(level, 0), pos.lots_remaining)
                    if lots_here > 0:
                        self._fill(pos, level, lots_here, current_ltp)
                        pos.booked_levels.add(level)
                        if level == "T2" and pos.n_targets >= 3 and config.TRAIL_SL_TO_T1_AFTER_T2:
                            pos.stoploss = max(pos.stoploss, pos.target1)   # trail the stop up to Target 1

            # Time stop (intraday calls only): the idea was a move within the hour - if Target 1 has not been reached by now, get out at the market.
            if (pos.lots_remaining > 0 and not pos.t1_alerted and (pos.context or {}).get("strategy") == "intraday_momentum"
                    and config.INTRADAY_TIME_STOP_MINUTES):   # (the setting being 0/None switches the time stop off)
                try:
                    age = (now - dt.datetime.fromisoformat(pos.opened_at)).total_seconds() / 60
                except (TypeError, ValueError):
                    age = 0
                if age >= config.time_stop_minutes(pos.opened_at) + pos.tstop_extra:
                    if self._time_stop_extend(pos, age, current_ltp, now):
                        pass                                          # healthy: the time stop moves out, the trade stays
                    else:
                        self._fill(pos, "TSTOP", pos.lots_remaining, current_ltp)
                        continue
            # Square-off (night session, config.FORCE_EXIT_TIME = 23:15): close everything still open at the market price.
            if force_exit and pos.lots_remaining > 0 and not pos.held_over:
                self._fill(pos, "TIME", pos.lots_remaining, current_ltp)
            # Expiry: an option cannot be held past its expiry.
            elif pos.lots_remaining > 0 and self.is_expired(pos, now):
                self._fill(pos, "EXPIRY", pos.lots_remaining, current_ltp)

    def _time_stop_extend(self, pos: PaperPosition, age: float, price: float, now) -> bool:
        """At the time stop: a trade that is still healthy gets INTRADAY_TIME_STOP_EXTEND more minutes. Healthy = the trade watch says FAVORING, or the
        premium is within +-FLAT_BAND of entry with price on the right side of VWAP and the 5-minute EMAs not against the trade. Never when the watch says
        EXIT, when the trade has already run INTRADAY_TIME_STOP_MAX minutes, or when fewer than INTRADAY_TIME_STOP_NEED_LEFT minutes remain before
        the square-off."""
        if pos.watch_state == "EXIT" or age >= config.INTRADAY_TIME_STOP_MAX:
            return False
        if config.minutes_to_square_off(now) < config.INTRADAY_TIME_STOP_NEED_LEFT:
            return False
        gain = (price / pos.entry - 1.0) if pos.entry else 0.0
        flat_ok = abs(gain) <= config.INTRADAY_TIME_STOP_FLAT_BAND and pos.watch_right_side
        if not (pos.watch_state == "FAVORING" or flat_ok):
            return False
        pos.tstop_extra += config.INTRADAY_TIME_STOP_EXTEND
        print(f"[paper] time stop of {pos.symbol} {pos.strike:g} {pos.option_type} moved out by {config.INTRADAY_TIME_STOP_EXTEND:g} min "
              f"(still healthy, {gain * 100:+.1f}%; now {config.time_stop_minutes(pos.opened_at) + pos.tstop_extra:.0f} min)")
        return True

    # ---- what happened AFTER an early exit ----------------------------------------------------------------------------
    @staticmethod
    def _follow_stop(pos: PaperPosition, f: dict, seen: set) -> float:
        """The stop the live plan would be using while we follow an early exit: the position's own stop at exit, moved up exactly as the plan does (to cost after
        Target 1, to Target 1 after Target 2). A cost-stop follow keeps its own looser stop."""
        if f.get("kind") == "cost_stop":
            return f.get("stop", pos.stoploss)
        stop = pos.stoploss
        if "T2" in seen:
            stop = max(stop, pos.target1)
        elif "T1" in seen:
            stop = max(stop, pos.entry)
        return stop

    def follow_up(self, pos: PaperPosition, ltp: float, day_high: float = None, day_low: float = None) -> bool:
        """Keep following a trade that was closed early (time stop / momentum exit): record whether the option later reached Target 1/2/3 or its stop.
        A new day high/low since the last look counts as a spike the price checks missed (the first look only sets the baseline). Returns True if
        the follow-up finished."""
        f = pos.follow
        if not f or f.get("done") or not ltp:
            return bool(f and f.get("done"))
        hi, lo = ltp, ltp
        if day_high and day_low:
            if "hi" in f:
                if day_high > f["hi"]:
                    hi = max(hi, day_high)
                if day_low < f["lo"]:
                    lo = min(lo, day_low)
            f["hi"] = max(f.get("hi", day_high), day_high)
            f["lo"] = min(f.get("lo", day_low), day_low)
        f["peak"], f["trough"] = max(f["peak"], hi), min(f["trough"], lo)
        f["last"] = ltp
        clock = dt.datetime.now().strftime("%H:%M")
        seen = {e["level"] for e in f["events"]}
        stop = self._follow_stop(pos, f, seen)
        levels = (("T2", pos.target2), ("T3", pos.target3)) if f.get("kind") == "cost_stop" else (("T1", pos.target1), ("T2", pos.target2), ("T3", pos.target3))
        if lo <= stop and not seen:
            f["events"].append({"level": "SL", "clock": clock})
            f["done"], f["end_price"] = True, stop
        else:
            for level, target in levels:
                if hi >= target and level not in seen:
                    f["events"].append({"level": level, "clock": clock})
            if any(e["level"] == "T3" for e in f["events"]):
                f["done"], f["end_price"] = True, pos.target3
            elif lo <= self._follow_stop(pos, f, {e["level"] for e in f["events"]}) and f["events"]:
                f["done"], f["ended"] = True, "stop after a target"
                f["end_price"] = self._follow_stop(pos, f, {e["level"] for e in f["events"]})
        return bool(f.get("done"))

    @staticmethod
    def _held_on(pos: PaperPosition, f: dict) -> dict:
        """What holding on would have paid after an early exit, replayed on the live plan (one lot sold at each target reached, the stop moved up as the plan
        does, the rest at the stop or - if nothing ended it - at the last price seen). No slippage is applied, so treat it as an estimate."""
        lots, size, entry = f.get("lots_at_exit") or 0, pos.lot_size, pos.entry
        targets = {"T1": pos.target1, "T2": pos.target2, "T3": pos.target3}
        booked = {x.level for x in pos.fills[:-1]}
        got, left = 0.0, lots
        for e in f["events"]:
            if e["level"] in targets and e["level"] not in booked and left > 0:
                got += (targets[e["level"]] - entry) * size
                left -= 1
        end = f.get("end_price") or f.get("last") or f["exit_price"]
        got += left * (end - entry) * size
        actual = round(sum(x.pnl for x in pos.fills), 2)
        held = round(f.get("pnl_before", 0.0) + got, 2)
        out = {"exit_loss_pct": f.get("loss_pct"), "minutes_open": f.get("minutes_open"), "exit_rule": f.get("rule", ""), "exit_reason": f.get("reason", ""),
               "lots_at_exit": lots, "end_price": round(end, 2), "actual_pnl": actual, "held_pnl": held, "held_vs_actual": round(held - actual, 2)}
        if f.get("exit_level") == "MOMEXIT":
            import candidate
            out["candidate_defer"] = candidate.momexit_defer(f.get("loss_pct"), f.get("minutes_open"))
        return out

    def following(self) -> list:
        return [p for p in self.open_positions if p.status == "CLOSED" and p.follow and not p.follow.get("done") and not p.shadow]

    def save_follow_rows(self, directory: str = None, finish: bool = False) -> int:
        """Append the finished follow-ups (all of them when `finish`, e.g. at the end of the day) to journal/follow.jsonl once each."""
        directory = directory or config.JOURNAL_DIR
        n = 0
        for p in self.open_positions:
            f = p.follow
            if not f or f.get("saved") or p.shadow:
                continue
            if not f.get("done"):
                if not finish:
                    continue
                f["done"], f["ended"] = True, "session end"
            f["saved"] = True
            row = {"date": str(p.opened_at)[:10], "symbol": p.symbol, "option_type": p.option_type, "strike": p.strike, "expiry": p.expiry,
                   "opened_at": p.opened_at, "entry": p.entry, "exit_level": f["exit_level"], "exit_clock": f["exit_clock"], "exit_price": f["exit_price"],
                   "peak_after": round(f["peak"], 2), "trough_after": round(f["trough"], 2),
                   "peak_gain_after_pct": round((f["peak"] / p.entry - 1) * 100, 1) if p.entry else None,
                   "kind": f.get("kind", "early_exit"), "levels_after": [e["level"] for e in f["events"]], "ended": f.get("ended", "stop or targets"), "target1": p.target1,
                   "target2": p.target2, "target3": p.target3, "stoploss": p.stoploss}
            try:
                row.update(self._held_on(p, f))
            except Exception as exc:
                print(f"[paper_trader] held-on figures not recorded (not fatal): {exc}")
            os.makedirs(directory, exist_ok=True)
            with open(os.path.join(directory, "follow.jsonl"), "a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            n += 1
        return n

    def exit_position(self, pos: PaperPosition, price: float, level: str):
        """Close the whole remaining position at `price` with the given level (used by the trade watch: level MOMEXIT)."""
        if pos.status == "CLOSED" or pos.lots_remaining <= 0:
            return
        self._fill(pos, level, pos.lots_remaining, price)

    def manual_close(self, pos: PaperPosition, price: float):
        """Immediately closes a position at a user-supplied/observed price -
        used when you've exited manually outside the bot (e.g. via your
        broker's app, especially for a held-over position) and tell the bot
        via the 'close SYMBOL [price]' Telegram command, so the day's
        trade-room count and P&L summary stay accurate."""
        if pos.status == "CLOSED" or pos.lots_remaining <= 0:
            return
        self._fill(pos, "MANUAL", pos.lots_remaining, price)

    def close_all(self, ltp_lookup, level: str = "TIME"):
        """Closes every still-open position at the latest known price (ltp_lookup(position) -> price or None). Used when the day's FINAL
        session ends, so nothing is left open overnight. Returns the number closed."""
        closed = 0
        for pos in self.open_positions + self.shadow_positions:
            if pos.status == "CLOSED" or pos.lots_remaining <= 0:
                continue
            price = ltp_lookup(pos)
            if price is None:
                continue
            self._fill(pos, level, pos.lots_remaining, price)
            closed += 1
        return closed

    def observe_range(self, pos: PaperPosition, day_high: float, day_low: float):
        """Catch what the price checks miss. Every quote carries the option's day high and day low; if the day HIGH has risen since we last looked, a new
        high was printed in between - even if the price has already fallen back - and a limit order resting at a target would have filled (the same for a
        new LOW and a resting stop). The first sighting only records the baseline. Never books anything from a high or low that was already there."""
        if pos.status == "CLOSED" or pos.lots_remaining <= 0 or not day_high or not day_low:
            return
        if pos.seen_high <= 0:
            pos.seen_high, pos.seen_low = float(day_high), float(day_low)
            return
        new_high = float(day_high) if day_high > pos.seen_high else None
        new_low = float(day_low) if day_low < pos.seen_low else None
        pos.seen_high, pos.seen_low = max(pos.seen_high, float(day_high)), min(pos.seen_low, float(day_low))
        if new_high is not None:
            pos.peak_price = max(pos.peak_price, new_high)
        if new_low is not None:
            pos.trough_price = new_low if pos.trough_price <= 0 else min(pos.trough_price, new_low)
        if new_high is not None or new_low is not None:
            self.apply_range(pos, new_high, new_low)

    def apply_range(self, pos: PaperPosition, high, low):
        """Book what resting orders would have done in a price RANGE: a stop fills at the stop price when the LOW reaches it (checked first - when a range holds
        both a stop and a target the order is unknown, so the cautious one wins), then the targets in order fill at their own price (a resting limit order,
        no slippage) when the HIGH reaches them. Mirrors mark_to_market's housekeeping (Target 1 alert, stop to cost, trail after Target 2)."""
        if pos.status == "CLOSED" or pos.lots_remaining <= 0:
            return
        if low is not None and low <= pos.stoploss:
            self._fill(pos, "SL", pos.lots_remaining, pos.stoploss)
            return
        if high is None:
            return
        levels = (("T1", pos.target1), ("T2", pos.target2), ("T3", pos.target3))[:pos.n_targets]
        for level, target_price in levels:
            if level in pos.booked_levels:
                continue
            if high < target_price:
                break
            if level == "T1" and not pos.t1_alerted:
                pos.t1_alerted, pos.t1_price = True, target_price
                pos.t1_at = dt.datetime.now().isoformat(timespec="seconds")
                if config.MOVE_SL_TO_COST_AFTER_T1:
                    pos.stoploss = max(pos.stoploss, pos.entry)
                if self.on_t1 and not pos.shadow:
                    try:
                        self.on_t1(pos, target_price)
                    except Exception as exc:
                        print(f"[paper_trader] on_t1 callback failed (not fatal): {exc}")
            lots_here = min(pos.lots_by_level.get(level, 0), pos.lots_remaining)
            if lots_here > 0:
                self._fill(pos, level, lots_here, target_price, slippage=False)
                pos.booked_levels.add(level)
                if level == "T2" and pos.n_targets >= 3 and config.TRAIL_SL_TO_T1_AFTER_T2:
                    pos.stoploss = max(pos.stoploss, pos.target1)
            if pos.status == "CLOSED":
                return

    def _fill(self, pos: PaperPosition, level: str, lots: int, price: float, slippage: bool = True):
        # Selling: you hit the bid, so assume the exit fills slightly BELOW the
        # quoted price (same slippage % as entry). Targets/stoploss triggers
        # were already decided on the quoted price before this point.
        # (slippage=False: a resting LIMIT order at a target fills at the target itself.)
        if slippage:
            price = round(price * (1 - config.PAPER_SLIPPAGE_PCT / 100), 2)
        else:
            price = round(price, 2)
        pnl = round((price - pos.entry) * lots * pos.lot_size, 2)
        fill = Fill(
            symbol=pos.symbol, option_type=pos.option_type, strike=pos.strike,
            expiry=pos.expiry, level=level, lots=lots, price=price, pnl=pnl,
            at=dt.datetime.now().isoformat(timespec="seconds"),
            entry=pos.entry, score=pos.score, win_probability=pos.win_probability, lot_size=pos.lot_size,
            reasons="; ".join(pos.reasons) if pos.reasons else "",
        )
        pos.fills.append(fill)
        pos.lots_remaining -= lots
        if not pos.shadow:
            self.capital += pnl
            self._append_log(fill)
        pos.status = "CLOSED" if pos.lots_remaining <= 0 else "PARTIAL"
        if pos.status == "CLOSED":
            cost_stop = (level == "SL" and pos.stoploss >= pos.entry and any(f.level in ("T1", "T2") for f in pos.fills))
            if (level in ("TSTOP", "MOMEXIT") or cost_stop) and not pos.shadow:
                pos.follow = {"exit_level": level, "exit_clock": dt.datetime.now().strftime("%H:%M"), "exit_price": price, "peak": price, "trough": price,
                              "events": [], "done": False}
                try:
                    opened = dt.datetime.fromisoformat(pos.opened_at)
                    pos.follow.update({"loss_pct": round((price / pos.entry - 1) * 100, 2) if pos.entry else None,
                                       "minutes_open": round((dt.datetime.now() - opened).total_seconds() / 60, 1),
                                       "lots_at_exit": lots, "pnl_before": round(sum(x.pnl for x in pos.fills[:-1]), 2),
                                       "rule": pos.watch_rule, "reason": pos.watch_note if level == "MOMEXIT" else ""})
                except Exception as exc:
                    print(f"[paper_trader] follow context not recorded (not fatal): {exc}")
                if cost_stop:
                    # stopped back at cost after Target 1: did the rest go on to reach T2/T3 before falling a little under the entry (a looser post-T1 stop)?
                    pos.follow["kind"] = "cost_stop"
                    pos.follow["stop"] = round(pos.entry * (1 - config.POST_T1_LOOSE_STOP_PCT / 100), 2)
            if not pos.shadow:
                self._append_result(pos)
            try:
                import journal
                journal.record_trade(pos)
            except Exception as exc:
                print(f"[paper_trader] journal entry failed (not fatal): {exc}")

        if self.on_fill and not pos.shadow:
            try:
                self.on_fill(pos, level, lots, price)
            except Exception as exc:
                print(f"[paper_trader] on_fill callback failed (not fatal): {exc}")

    def _append_log(self, fill: Fill):
        with open(self.log_file, "a", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(asdict(fill).keys()))
            writer.writerow(asdict(fill))

    def summary(self) -> dict:
        all_fills = [f for pos in self.open_positions for f in pos.fills]
        closed_positions = [p for p in self.open_positions if p.status == "CLOSED"]
        wins = [p for p in closed_positions if sum(f.pnl for f in p.fills) > 0]
        return {
            "capital": round(self.capital, 2),
            "positions_closed": len(closed_positions),
            "wins": len(wins),
            "win_rate_pct": round(100 * len(wins) / len(closed_positions), 1) if closed_positions else 0.0,
            "total_pnl": round(sum(f.pnl for f in all_fills), 2),
            "open_or_partial": len([p for p in self.open_positions if p.status != "CLOSED"]),
            "fills_logged": len(all_fills),
        }
