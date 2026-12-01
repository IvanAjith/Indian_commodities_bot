"""
angelone_provider.py
---------------------
Live data provider for MCX commodity options, backed by Angel One SmartAPI. It implements the same interface the rest of the
bot uses (`get_snapshots(universe)`, `get_underlying_snapshot(symbol)` -> UnderlyingSnapshot), so screener.py / strategy.py /
paper_trader.py do not care that the underlying is now a commodity FUTURES contract instead of an NSE stock or index.

How MCX differs from the equity bot's NSE feed
  * Options on MCX commodities are options on a FUTURES contract (exch_seg "MCX"; futures instrumenttype FUTCOM, options OPTFUT).
    The "spot" price of a commodity is therefore the LTP of the futures contract of the matching month: for an option expiring
    on date E, the underlying is the first futures contract expiring on or after E.
  * Daily history comes from that futures contract's candles. A futures contract only lists for a few months, so when it has
    too little history the nearer contract's candles are stitched in (back-adjusted to the new contract's price level).
  * The strike scale in the instrument master (strike x 100 for NSE) is NOT assumed: it is detected per commodity by comparing
    the strikes with the live futures price (see _scale).
  * Everything runs in one exchange segment ("MCX") - futures and options quotes both come from getMarketData("FULL", {"MCX": ...}).

STATUS: written against Angel One's documented API and the NSE version that was verified live on 2026-07-06, but NOT yet run
against a live MCX login. Run `python diagnose_angelone.py` first (it prints the real MCX instrument rows and quote fields) and
fix any field name that differs before trusting a session.

CREDENTIALS: read only from environment variables (MCX_ANGELONE_API_KEY / _CLIENT_CODE / _PIN / _TOTP_SECRET - a separate SmartAPI app from the NSE bot), never from a file.
"""

import os
import json
import time
import statistics
import threading
import datetime as dt
from concurrent.futures import ThreadPoolExecutor

import pandas as pd
import requests

from data_fetcher import UnderlyingSnapshot, OptionQuote
import config
from indicators import ema

INSTRUMENT_MASTER_URL = (
    "https://margincalculator.angelone.in/OpenAPI_File/files/OpenAPIScripMaster.json"
)
INSTRUMENT_CACHE_FILE = "angelone_instruments_cache.json"
INSTRUMENT_CACHE_MAX_AGE_HOURS = 20

EXCHANGE = "MCX"

# SmartAPI's data endpoints rate-limit aggressively ("Access denied because of exceeding access rate" / "Too many requests",
# errorcode AB1021) - same underlying problem, solved by throttling plus backoff.
MIN_SECONDS_BETWEEN_CALLS = 1.5   # deliberately gentler than the NSE bot (1.0 s): this bot may share an Angel One account with it
RATE_LIMIT_RETRY_DELAYS = [3.0, 8.0, 15.0]
_RATE_LIMIT_MARKERS = ("exceeding access rate", "too many requests", "ab1021", "429")

_last_call_at = [0.0]

# Diagnostics shown in the end-of-day summary
STATS = {"calls": 0, "rate_limit_retries": 0}

CANDLE_WORKERS = 1
CANDLE_MIN_GAP = 1.0
_candle_gate = threading.Lock()
_last_candle_at = [0.0]

_call_lock = threading.RLock()   # the scan thread and the fast open-trade price check share this


def _throttled_call(fn, *args, **kwargs):
    """Minimum gap between calls plus retry-with-backoff for rate-limit errors. One call at a time."""
    with _call_lock:
        return _throttled_call_locked(fn, *args, **kwargs)


def _throttled_call_locked(fn, *args, **kwargs):
    elapsed = time.time() - _last_call_at[0]
    if elapsed < MIN_SECONDS_BETWEEN_CALLS:
        time.sleep(MIN_SECONDS_BETWEEN_CALLS - elapsed)

    last_exc = None
    for attempt, delay in enumerate([0] + RATE_LIMIT_RETRY_DELAYS):
        if delay:
            time.sleep(delay)
        try:
            STATS["calls"] += 1
            result = fn(*args, **kwargs)
            _last_call_at[0] = time.time()
            return result
        except Exception as exc:
            last_exc = exc
            _last_call_at[0] = time.time()
            if not any(marker in str(exc).lower() for marker in _RATE_LIMIT_MARKERS):
                raise
            STATS["rate_limit_retries"] += 1
    raise last_exc


def _throttled_candle_call(fn, *args, **kwargs):
    """Like _throttled_call but safe to use from several threads at once (candle downloads only)."""
    last_exc = None
    for attempt, delay in enumerate([0] + RATE_LIMIT_RETRY_DELAYS):
        if delay:
            time.sleep(delay)
        with _candle_gate:
            wait = CANDLE_MIN_GAP - (time.time() - _last_candle_at[0])
            if wait > 0:
                time.sleep(wait)
            _last_candle_at[0] = time.time()
        try:
            STATS["calls"] += 1
            return fn(*args, **kwargs)
        except Exception as exc:
            last_exc = exc
            if not any(marker in str(exc).lower() for marker in _RATE_LIMIT_MARKERS):
                raise
            STATS["rate_limit_retries"] += 1
    raise last_exc


def _require_credentials() -> dict:
    # .strip(): secrets pasted into GitHub/env files often carry a hidden trailing newline or space.
    def _clean(name):
        return (os.environ.get(name) or "").strip()
    creds = {
        "api_key": _clean("MCX_ANGELONE_API_KEY"),
        "client_code": _clean("MCX_ANGELONE_CLIENT_CODE"),
        "pin": _clean("MCX_ANGELONE_PIN"),
        "totp_secret": _clean("MCX_ANGELONE_TOTP_SECRET").replace(" ", ""),
    }
    missing = [k for k, v in creds.items() if not v]
    if missing:
        raise RuntimeError(
            f"Missing Angel One credentials in environment: {missing}. "
            f"Set MCX_ANGELONE_API_KEY / MCX_ANGELONE_CLIENT_CODE / MCX_ANGELONE_PIN / MCX_ANGELONE_TOTP_SECRET (see README). This bot deliberately does NOT read the NSE bot's ANGELONE_* names."
        )
    return creds


def _parse_expiry(expiry: str) -> dt.date:
    """Angel One expiry strings look like '19DEC2026' - NOT sortable as text across months. Always sort by this date."""
    return dt.datetime.strptime(expiry, "%d%b%Y").date()


def commodity_names() -> list:
    """Commodities to scan: config.INDEX_UNIVERSE = the main list plus the mini contracts when config.INCLUDE_MINI_CONTRACTS."""
    return list(dict.fromkeys(config.INDEX_UNIVERSE))


class AngelOneDataProvider:
    STRIKES_EACH_SIDE = 3         # ATM +/- this many strikes, per option type
    MAX_TOKENS_PER_REQUEST = 40   # getMarketData rejects overly large batches
    MIN_HISTORY_ROWS = 30         # below this the nearer futures contract's history is stitched in

    def __init__(self):
        try:
            from SmartApi import SmartConnect
            import pyotp
        except ImportError as exc:
            raise RuntimeError("Run `pip3 install smartapi-python pyotp` first.") from exc

        creds = _require_credentials()
        self.smart_api = SmartConnect(creds["api_key"])
        totp = pyotp.TOTP(creds["totp_secret"]).now()
        session = self.smart_api.generateSession(creds["client_code"], creds["pin"], totp)
        if not session or not session.get("status"):
            raise RuntimeError(f"Angel One login failed: {session}")

        self.instruments = self._load_instrument_master()
        self._build_indexes()
        self._history_cache = {}      # {tuple of tokens: (fetched_at, DataFrame)}
        self._history_cache_max_age = 8 * 3600
        self._iv_cache = {}
        self._universe_cache = None   # (date, [(symbol, True), ...])
        self._scale_cache = {}        # {symbol: 1 or 100} - strike scale in the instrument master
        self.watch_contracts = set()  # {(symbol, strike, option_type, expiry)} of trades we hold
        self._oi_state = None
        self._oi_dirty = False
        self._oi_close = None          # {"YYYY-MM-DD": {token: last OI reading that day}} - the day-over-day baseline (state/oi_close.json)
        self._oi_close_dirty = False
        self._vol_profile = {}         # {symbol: (fetched_at, [per-day cumulative volume curves] or None)}
        self.oi_stats = {"prev_close": 0, "session": 0}

    # -- instrument master -------------------------------------------------
    def _load_instrument_master(self) -> list:
        if (os.path.exists(INSTRUMENT_CACHE_FILE)
                and time.time() - os.path.getmtime(INSTRUMENT_CACHE_FILE) < INSTRUMENT_CACHE_MAX_AGE_HOURS * 3600):
            with open(INSTRUMENT_CACHE_FILE) as f:
                return json.load(f)
        resp = requests.get(INSTRUMENT_MASTER_URL, timeout=60)
        resp.raise_for_status()
        instruments = resp.json()
        with open(INSTRUMENT_CACHE_FILE, "w") as f:
            json.dump(instruments, f)
        return instruments

    def _build_indexes(self):
        """One pass over the instrument master: MCX futures and options grouped by commodity name."""
        self._fut_index = {}   # "CRUDEOIL" -> [futures instruments, soonest expiry first]
        self._opt_index = {}   # "CRUDEOIL" -> [option instruments]
        for i in self.instruments:
            if i.get("exch_seg") != EXCHANGE:
                continue
            name = (i.get("name") or "").upper()
            itype = (i.get("instrumenttype") or "").upper()
            sym = (i.get("symbol") or "").upper()
            if not name or not i.get("expiry"):
                continue
            if itype.startswith("OPT") and (sym.endswith("CE") or sym.endswith("PE")):
                self._opt_index.setdefault(name, []).append(i)
            elif itype.startswith("FUT"):
                self._fut_index.setdefault(name, []).append(i)

        def exp(i):
            try:
                return _parse_expiry(i["expiry"])
            except Exception:
                return dt.date.max
        for lst in self._fut_index.values():
            lst.sort(key=exp)

    # -- futures / expiry / strike helpers ---------------------------------
    def _live_futures(self, symbol: str) -> list:
        today = dt.date.today()
        out = []
        for i in self._fut_index.get(symbol.upper(), []):
            try:
                if _parse_expiry(i["expiry"]) >= today:
                    out.append(i)
            except Exception:
                continue
        return out

    def _option_expiries(self, symbol: str) -> list:
        """Live option expiry strings of a commodity, soonest first."""
        today = dt.date.today()
        exps = set()
        for i in self._opt_index.get(symbol.upper(), []):
            try:
                if _parse_expiry(i["expiry"]) >= today:
                    exps.add(i["expiry"])
            except Exception:
                continue
        return sorted(exps, key=_parse_expiry)

    def _future_for(self, symbol: str, option_expiry: str = None):
        """The futures contract that underlies an option expiry: the first future expiring on or after it (else the
        last live one). With no expiry given, the nearest live future."""
        futs = self._live_futures(symbol)
        if not futs:
            return None
        if option_expiry:
            e = _parse_expiry(option_expiry)
            for f in futs:
                if _parse_expiry(f["expiry"]) >= e:
                    return f
            return futs[-1]
        return futs[0]

    def _underlying_for(self, symbol: str):
        """(nearest option expiry or None, futures instrument or None) used as this commodity's price source today."""
        exps = self._option_expiries(symbol)
        expiry = exps[0] if exps else None
        return expiry, self._future_for(symbol, expiry)

    def _find_equity_or_index_token(self, symbol: str, is_index: bool = True) -> dict:
        """Kept under its old name for callers: the futures instrument that prices this commodity."""
        _, fut = self._underlying_for(symbol)
        if not fut:
            raise ValueError(f"No live MCX futures contract found for {symbol} - run diagnose_angelone.py to inspect the "
                             f"instrument master.")
        return fut

    @staticmethod
    def _lot(symbol: str, inst) -> int:
        """Rupees per Re 1 move of the premium: the master's lotsize x config.LOT_MULTIPLIER (gold is quoted per 10 g, see config)."""
        raw = float(inst.get("lotsize", 1) or 1)
        return max(int(round(raw * config.LOT_MULTIPLIER.get(symbol.upper(), 1))), 1)

    @staticmethod
    def _raw_strike(inst) -> float:
        return float(inst.get("strike") or 0)

    def _scale(self, symbol: str, spot: float = None) -> float:
        """Divisor that turns the instrument master's strike into a price (1 or 100). Detected by comparing the strikes of
        this commodity's options with the futures price; cached. Falls back to 100 (the NSE convention) if it cannot tell."""
        sym = symbol.upper()
        if sym in self._scale_cache:
            return self._scale_cache[sym]
        if spot is None:
            try:
                spot = self._future_spot(sym)
            except Exception:
                spot = None
        strikes = [self._raw_strike(i) for i in self._opt_index.get(sym, []) if self._raw_strike(i) > 0]
        if not strikes or not spot or spot <= 0:
            return 100.0          # not cached: try again next time
        med = statistics.median(strikes)
        best = min((1.0, 100.0), key=lambda sc: abs(med / sc / spot - 1))
        self._scale_cache[sym] = best
        return best

    def _strike(self, symbol: str, inst) -> float:
        return self._raw_strike(inst) / self._scale(symbol)

    def _future_spot(self, symbol: str) -> float:
        fut = self._find_equity_or_index_token(symbol)
        return self._get_ltp(EXCHANGE, fut["symbol"], fut["token"])

    # -- market data ---------------------------------------------------
    def _get_ltp(self, exchange: str, tradingsymbol: str, token: str) -> float:
        data = _throttled_call(self.smart_api.ltpData, exchange, tradingsymbol, token)
        return float(data["data"]["ltp"])

    def _market_data(self, exchange: str, tokens: list) -> dict:
        """Batched getMarketData("FULL") -> {token(str): row}; one API call per MAX_TOKENS_PER_REQUEST tokens. A failed batch
        is logged and skipped (callers fall back / skip the affected symbols)."""
        out = {}
        for i in range(0, len(tokens), self.MAX_TOKENS_PER_REQUEST):
            chunk = tokens[i:i + self.MAX_TOKENS_PER_REQUEST]
            try:
                resp = _throttled_call(self.smart_api.getMarketData, "FULL", {exchange: chunk})
            except Exception as exc:
                print(f"[angelone] getMarketData {exchange} batch of {len(chunk)} failed: {exc}")
                continue
            for row in (resp.get("data", {}).get("fetched", []) if resp else []):
                out[str(row.get("symbolToken"))] = row
        return out

    def quick_prices(self, contracts) -> dict:
        """Fast price check for contracts we hold: {(symbol, strike, option_type, expiry): ltp}. One batched quote call, no
        history and no option chain, so targets/stoploss are noticed within seconds, not scan-minutes."""
        cache = self.__dict__.setdefault("_quick_inst", {})
        wanted = {}
        for key in contracts:
            if key not in cache:
                hs, hk, ht, he = key
                cache[key] = self._find_contract(hs, hk, ht, he)
            if cache[key]:
                wanted[key] = str(cache[key]["token"])
        if not wanted:
            return {}
        rows = self._market_data(EXCHANGE, list(dict.fromkeys(wanted.values())))
        out = {}
        self.last_ranges = {}          # {key: (day high, day low)} of the same quote, for the spike check (PaperTradingAccount.observe_range)
        for key, token in wanted.items():
            row = rows.get(token)
            if row and row.get("ltp"):
                out[key] = float(row["ltp"])
                self.last_ranges[key] = (float(row.get("high", 0) or 0), float(row.get("low", 0) or 0))
        return out

    # -- daily history -----------------------------------------------------
    def _candles_daily(self, token: str, days: int = 60) -> pd.DataFrame:
        to_date = dt.date.today()
        from_date = to_date - dt.timedelta(days=days * 2)
        params = {
            "exchange": EXCHANGE,
            "symboltoken": token,
            "interval": "ONE_DAY",
            "fromdate": from_date.strftime("%Y-%m-%d 09:00"),
            "todate": to_date.strftime("%Y-%m-%d 23:59"),
        }
        resp = _throttled_candle_call(self.smart_api.getCandleData, params)
        rows = []
        for c in (resp.get("data", []) if resp else []):
            # documented shape: [timestamp, open, high, low, close, volume]
            rows.append({
                "CH_TIMESTAMP": str(c[0])[:10],
                "CH_OPENING_PRICE": c[1],
                "CH_TRADE_HIGH_PRICE": c[2],
                "CH_TRADE_LOW_PRICE": c[3],
                "CH_CLOSING_PRICE": c[4],
                "CH_PREVIOUS_CLS_PRICE": rows[-1]["CH_CLOSING_PRICE"] if rows else c[4],
                "CH_TOT_TRADED_QTY": c[5],
            })
        return pd.DataFrame(rows)

    @staticmethod
    def _stitch(older: pd.DataFrame, newer: pd.DataFrame) -> pd.DataFrame:
        """Prepend the older contract's rows (dates before `newer` starts), scaled so the two join at the same price level
        (back-adjusted), and recompute the previous-close column."""
        if older is None or older.empty:
            return newer
        if newer is None or newer.empty:
            return older
        first = str(newer["CH_TIMESTAMP"].iloc[0])
        prior = older[older["CH_TIMESTAMP"].astype(str) < first].copy()
        if prior.empty:
            return newer
        same_day = older[older["CH_TIMESTAMP"].astype(str) == first]
        ref_old = float((same_day if not same_day.empty else prior)["CH_CLOSING_PRICE"].iloc[-1 if same_day.empty else 0])
        ref_new = float(newer["CH_CLOSING_PRICE"].iloc[0])
        ratio = ref_new / ref_old if ref_old > 0 else 1.0
        for col in ("CH_OPENING_PRICE", "CH_TRADE_HIGH_PRICE", "CH_TRADE_LOW_PRICE", "CH_CLOSING_PRICE"):
            prior[col] = pd.to_numeric(prior[col], errors="coerce") * ratio
        out = pd.concat([prior, newer], ignore_index=True)
        out["CH_PREVIOUS_CLS_PRICE"] = out["CH_CLOSING_PRICE"].shift(1).fillna(out["CH_CLOSING_PRICE"])
        return out

    def _history_for(self, symbol: str, fut: dict) -> pd.DataFrame:
        """Daily history of the commodity: the underlying future's candles, with the nearer contract's candles stitched in
        when the new contract is too young to have MIN_HISTORY_ROWS."""
        futs = self._live_futures(symbol)
        chain = [fut]
        if futs and fut["token"] != futs[0]["token"]:
            chain = [futs[0], fut]
        key = tuple(str(f["token"]) for f in chain)
        cached = self._history_cache.get(key)
        if cached and time.time() - cached[0] < self._history_cache_max_age:
            return cached[1]
        df = self._candles_daily(chain[-1]["token"])
        if len(df) < self.MIN_HISTORY_ROWS and len(chain) > 1:
            df = self._stitch(self._candles_daily(chain[0]["token"]), df)
        self._history_cache[key] = (time.time(), df)
        return df

    def _get_historical_daily(self, symbol: str, fut: dict) -> pd.DataFrame:
        return self._history_for(symbol, fut)

    @staticmethod
    def _with_live_today(history: pd.DataFrame, spot: float) -> pd.DataFrame:
        """Make sure the last row is TODAY's, carrying the live price, so RSI/EMA/breakout checks see the current price even
        though the daily history is downloaded only once. Volume is not taken from this row (the screener uses the live traded
        volume)."""
        if history is None or history.empty or "CH_TIMESTAMP" not in history:
            return history
        today = dt.date.today().isoformat()
        last = str(history["CH_TIMESTAMP"].iloc[-1])
        if last > today:
            return history
        if last < today:
            row = {c: None for c in history.columns}
            row.update({
                "CH_TIMESTAMP": today,
                "CH_OPENING_PRICE": float(spot), "CH_TRADE_HIGH_PRICE": float(spot), "CH_TRADE_LOW_PRICE": float(spot),
                "CH_CLOSING_PRICE": float(spot),
                "CH_PREVIOUS_CLS_PRICE": float(history["CH_CLOSING_PRICE"].iloc[-1]),
                "CH_TOT_TRADED_QTY": 0,
            })
            return pd.concat([history, pd.DataFrame([row])], ignore_index=True)
        df = history.copy()
        idx = df.index[-1]
        df.loc[idx, "CH_CLOSING_PRICE"] = float(spot)
        df.loc[idx, "CH_TRADE_HIGH_PRICE"] = max(float(df.loc[idx, "CH_TRADE_HIGH_PRICE"]), float(spot))
        df.loc[idx, "CH_TRADE_LOW_PRICE"] = min(float(df.loc[idx, "CH_TRADE_LOW_PRICE"]), float(spot))
        return df

    def _load_iv_map(self, symbol: str, expiry: str) -> dict:
        """Best-effort IV via optionGreek, keyed by (strike, option_type). {} on any failure. Only used when
        config.FETCH_IV is True (this endpoint may not cover MCX - untested)."""
        cache_key = (symbol, expiry)
        cached = self._iv_cache.get(cache_key)
        if cached and time.time() - cached[0] < 300:
            return cached[1]
        try:
            resp = _throttled_call(self.smart_api.optionGreek, {"name": symbol, "expirydate": expiry})
            iv_map = {}
            for row in (resp.get("data", []) if resp else []):
                strike = float(row.get("strikePrice", 0))
                iv_map[(strike, "CE")] = float(row.get("impliedVolatility", 0) or 0)
                if "optionType" in row:
                    iv_map[(strike, row["optionType"])] = float(row.get("impliedVolatility", 0) or 0)
            self._iv_cache[cache_key] = (time.time(), iv_map)
            return iv_map
        except Exception:
            return {}

    OI_CLOSE_FILE = "state/oi_close.json"

    def _load_oi_close(self):
        if self._oi_close is None:
            self._oi_close = {}
            try:
                with open(self.OI_CLOSE_FILE) as f:
                    self._oi_close = json.load(f).get("days", {})
            except Exception:
                self._oi_close = {}
        return self._oi_close

    def _oi_change_pct(self, token: str, current_oi: int, cache_file: str = "angelone_oi_history.json"):
        """Open-interest change in % and what it is measured against: (pct, "prev_close" | "session").

        Preferred baseline: YESTERDAY's last reading of this contract (saved by the previous day's sessions in state/oi_close.json), so the build-up of
        the whole day - including the MCX morning this bot does not watch - counts. A contract the bot did not read yesterday (the at-the-money strikes
        move) falls back to the bot's first reading of today, which is weaker early in the session."""
        today = dt.date.today().isoformat()
        days = self._load_oi_close()
        # remember this reading as today's latest (becomes tomorrow's baseline)
        days.setdefault(today, {})[token] = current_oi
        self._oi_close_dirty = True
        prev_dates = sorted(d for d in days if d < today)
        for d in reversed(prev_dates):
            base = days[d].get(token)
            if base:
                self.oi_stats["prev_close"] += 1
                return round((current_oi - base) / base * 100, 2), "prev_close"
        # fallback: the bot's first reading today
        if self._oi_state is None:
            self._oi_state = {}
            if os.path.exists(cache_file):
                try:
                    with open(cache_file) as f:
                        self._oi_state = json.load(f)
                except Exception:
                    self._oi_state = {}
        day_entry = self._oi_state.setdefault(today, {})
        first_oi = day_entry.get(token)
        if first_oi is None:
            day_entry[token] = current_oi
            first_oi = current_oi
            self._oi_dirty = True
        self.oi_stats["session"] += 1
        if not first_oi:
            return 0.0, "session"
        return round((current_oi - first_oi) / first_oi * 100, 2), "session"

    def flush_oi_baseline(self, cache_file: str = "angelone_oi_history.json"):
        if self._oi_dirty and self._oi_state is not None:
            self._oi_state = {k: v for k, v in sorted(self._oi_state.items())[-2:]}
            try:
                with open(cache_file, "w") as f:
                    json.dump(self._oi_state, f)
            except Exception as exc:
                print(f"[angelone] could not save OI baseline (not fatal): {exc}")
            self._oi_dirty = False
        if self._oi_close_dirty and self._oi_close is not None:
            keep = dict(sorted(self._oi_close.items())[-4:])       # today + the last three days
            self._oi_close = keep
            try:
                os.makedirs(os.path.dirname(self.OI_CLOSE_FILE), exist_ok=True)
                tmp = self.OI_CLOSE_FILE + ".tmp"
                with open(tmp, "w") as f:
                    json.dump({"days": keep}, f)
                os.replace(tmp, self.OI_CLOSE_FILE)
            except Exception as exc:
                print(f"[angelone] could not save the day-over-day OI baseline (not fatal): {exc}")
            self._oi_close_dirty = False

    # -- option chain helpers --------------------------------------------
    def _pick_near_atm(self, symbol: str, is_index: bool, spot: float, strikes_each_side: int = None):
        """Nearest-expiry option instruments around the money: (expiry, [instruments])."""
        expiries = self._option_expiries(symbol)
        if not expiries:
            return None, []
        nearest_expiry = expiries[0]
        this_expiry = [i for i in self._opt_index.get(symbol.upper(), []) if i["expiry"] == nearest_expiry]
        scale = self._scale(symbol, spot)
        n = self.STRIKES_EACH_SIDE if strikes_each_side is None else strikes_each_side
        near_atm = []
        for opt_type in ("CE", "PE"):
            side = [i for i in this_expiry if i["symbol"].upper().endswith(opt_type)]
            side.sort(key=lambda i: abs(self._raw_strike(i) / scale - spot))
            near_atm.extend(side[: n * 2 + 1])
        return nearest_expiry, near_atm

    def _quotes_from_rows(self, symbol: str, expiry: str, near_atm: list, rows: dict) -> list:
        iv_map = self._load_iv_map(symbol, expiry) if config.FETCH_IV else {}
        scale = self._scale(symbol)
        quotes = []
        for inst in near_atm:
            row = rows.get(str(inst["token"]))
            if not row:
                continue
            strike = self._raw_strike(inst) / scale
            option_type = "CE" if inst["symbol"].upper().endswith("CE") else "PE"
            current_oi = int(row.get("opnInterest", 0) or 0)
            oi_pct, oi_base = self._oi_change_pct(inst["token"], current_oi)
            quotes.append(OptionQuote(
                symbol=symbol,
                expiry=inst.get("expiry") or expiry,
                strike=strike,
                option_type=option_type,
                ltp=float(row.get("ltp", 0)),
                oi=current_oi,
                oi_change_pct=oi_pct,
                oi_base=oi_base,
                iv=iv_map.get((strike, option_type), 0.0),
                volume=int(row.get("tradeVolume", 0) or 0),
                lot_size=self._lot(symbol, inst),   # from the instrument master, adjusted by config.LOT_MULTIPLIER
                day_high=float(row.get("high", 0) or 0),
                day_low=float(row.get("low", 0) or 0),
            ))
        return quotes

    def _get_option_chain(self, symbol: str, is_index: bool, spot: float) -> list:
        """Single-symbol path (used by get_underlying_snapshot / diagnostics)."""
        nearest_expiry, near_atm = self._pick_near_atm(symbol, is_index, spot)
        if not near_atm:
            return []
        rows = self._market_data(EXCHANGE, [i["token"] for i in near_atm])
        return self._quotes_from_rows(symbol, nearest_expiry, near_atm, rows)

    def _find_contract(self, symbol: str, strike: float, option_type: str, expiry: str = None, tol: float = 1e-6):
        """Instrument for one option: closest strike within `tol` (exact by default), on the given expiry or else the nearest
        live expiry. None if there is no such contract."""
        today = dt.date.today()
        scale = self._scale(symbol)
        best = None   # (strike difference, expiry date, instrument)
        for i in self._opt_index.get(symbol.upper(), []):
            if not i["symbol"].upper().endswith(option_type):
                continue
            diff = abs(self._raw_strike(i) / scale - strike)
            if diff > tol:
                continue
            if expiry is not None:
                if i.get("expiry") != expiry:
                    continue
                e = today
            else:
                try:
                    e = _parse_expiry(i["expiry"])
                except Exception:
                    continue
                if e < today:
                    continue
            if best is None or (round(diff, 6), e) < (round(best[0], 6), best[1]):
                best = (diff, e, i)
        return best[2] if best else None

    def contract_info(self, symbol: str, strike: float, option_type: str):
        """(expiry, lot_size, actual_strike) of the nearest-expiry contract, from the instrument master (no API call). A
        rounded strike typed by hand still matches: the closest strike within 0.5 is used."""
        inst = (self._find_contract(symbol, strike, option_type)
                or self._find_contract(symbol, strike, option_type, tol=0.51))
        if not inst:
            return None
        return inst["expiry"], self._lot(symbol, inst), self._strike(symbol, inst)

    # -- universe --------------------------------------------------------
    def get_universe(self) -> list:
        """[(symbol, True), ...] to scan today: the commodities in config that have a live futures contract AND live options.
        Built once per day; the scanned names are saved as journal/universe-<date>.txt."""
        today = dt.date.today()
        if self._universe_cache and self._universe_cache[0] == today:
            return self._universe_cache[1]
        universe, skipped = [], []
        for name in commodity_names():
            if self._live_futures(name) and self._option_expiries(name):
                universe.append((name, True))
            else:
                skipped.append(name)
        if skipped:
            print(f"[angelone] no live futures/options in the instrument master for: {', '.join(skipped)} (skipped)")
        self._universe_cache = (today, universe)
        try:
            os.makedirs(config.JOURNAL_DIR, exist_ok=True)
            with open(os.path.join(config.JOURNAL_DIR, f"universe-{today.isoformat()}.txt"), "w") as fh:
                fh.write("\n".join(sym for sym, _ in universe) + "\n")
            print(f"[angelone] scanning {len(universe)} commodities: " + ", ".join(sym for sym, _ in universe))
        except Exception:
            pass
        return universe

    def get_intraday_context(self, symbol: str, is_index: bool = True):
        """The commodity's 15-MINUTE picture right now (information for the journal and alert text; changes no score):
        EMA9 vs EMA20 on 15-minute candles of the underlying future and the price vs the day's VWAP. None if unreadable."""
        try:
            fut = self._find_equity_or_index_token(symbol)
            now = dt.datetime.now()
            params = {
                "exchange": EXCHANGE, "symboltoken": fut["token"], "interval": "FIFTEEN_MINUTE",
                "fromdate": (now - dt.timedelta(days=5)).strftime("%Y-%m-%d 09:00"),
                "todate": now.strftime("%Y-%m-%d %H:%M"),
            }
            resp = _throttled_candle_call(self.smart_api.getCandleData, params)
            rows = resp.get("data", []) if resp else []
            if len(rows) < 21:
                STATS["intraday_fail"] = STATS.get("intraday_fail", 0) + 1
                return None
            closes = pd.Series([float(r[4]) for r in rows])
            e9, e20 = ema(closes, 9).iloc[-1], ema(closes, 20).iloc[-1]
            today = now.date().isoformat()
            today_rows = [r for r in rows if str(r[0])[:10] == today]
            vol = sum(float(r[5] or 0) for r in today_rows)
            vwap = (sum((float(r[2]) + float(r[3]) + float(r[4])) / 3 * float(r[5] or 0) for r in today_rows) / vol) if vol > 0 else None
            if vwap is None and today_rows:   # no volume in the candles: plain average of today's typical prices
                vwap = sum((float(r[2]) + float(r[3]) + float(r[4])) / 3 for r in today_rows) / len(today_rows)
            last = float(closes.iloc[-1])
            prev_dates = sorted({str(r[0])[:10] for r in rows if str(r[0])[:10] < today})
            prev_rows = [r for r in rows if prev_dates and str(r[0])[:10] == prev_dates[-1]]
            STATS["intraday_ok"] = STATS.get("intraday_ok", 0) + 1
            return {"ema9_15m": round(float(e9), 2), "ema20_15m": round(float(e20), 2), "ema_up_15m": bool(e9 > e20),
                    "vwap": round(vwap, 2) if vwap else None, "above_vwap": (last >= vwap) if vwap else None,
                    "last": round(last, 2), "candles_today": len(today_rows), "asof": now.strftime("%H:%M"),
                    "day_high": round(max(float(r[2]) for r in today_rows), 2) if today_rows else None,
                    "day_low": round(min(float(r[3]) for r in today_rows), 2) if today_rows else None,
                    "prev_high": round(max(float(r[2]) for r in prev_rows), 2) if prev_rows else None,
                    "prev_low": round(min(float(r[3]) for r in prev_rows), 2) if prev_rows else None}
        except Exception as exc:
            STATS["intraday_fail"] = STATS.get("intraday_fail", 0) + 1
            if STATS["intraday_fail"] <= 3:
                print(f"[angelone] intraday context for {symbol} unavailable: {exc}")
            return None

    def get_candles_5m(self, symbol: str, is_index: bool = True):
        """The underlying future's 5-minute candles for the last few days ([[timestamp, o, h, l, c, volume], ...]) for the intraday-momentum signal.
        Cached for config.INTRADAY_CANDLE_REFRESH_SECONDS per commodity; None if they cannot be read (the signal then simply does not fire)."""
        cache = self.__dict__.setdefault("_c5_cache", {})
        hit = cache.get(symbol)
        if hit and time.time() - hit[0] < config.INTRADAY_CANDLE_REFRESH_SECONDS:
            return hit[1]
        rows = None
        try:
            fut = self._find_equity_or_index_token(symbol)
            now = dt.datetime.now()
            params = {"exchange": EXCHANGE, "symboltoken": fut["token"], "interval": "FIVE_MINUTE",
                      "fromdate": (now - dt.timedelta(days=4)).strftime("%Y-%m-%d 09:00"), "todate": now.strftime("%Y-%m-%d %H:%M")}
            resp = _throttled_candle_call(self.smart_api.getCandleData, params)
            rows = (resp.get("data", []) if resp else []) or None
        except Exception as exc:
            STATS["c5_fail"] = STATS.get("c5_fail", 0) + 1
            if STATS["c5_fail"] <= 3:
                print(f"[angelone] 5-minute candles for {symbol} unavailable: {exc}")
        cache[symbol] = (time.time(), rows)
        return rows

    def traded_today(self):
        """True/False: does the first commodity have a daily candle dated today (i.e. MCX is actually trading)? None if it
        cannot be determined (the caller then carries on - this check must never block a real trading day)."""
        try:
            today = dt.date.today()
            for name in commodity_names():
                futs = self._live_futures(name)
                if not futs:
                    continue
                params = {
                    "exchange": EXCHANGE, "symboltoken": futs[0]["token"], "interval": "ONE_DAY",
                    "fromdate": (today - dt.timedelta(days=7)).strftime("%Y-%m-%d 09:00"),
                    "todate": today.strftime("%Y-%m-%d 23:59"),
                }
                resp = _throttled_call(self.smart_api.getCandleData, params)
                candles = resp.get("data", []) if resp else []
                if not candles:
                    continue
                return str(candles[-1][0])[:10] == today.isoformat()
            return None
        except Exception as exc:
            print(f"[angelone] could not check whether MCX traded today: {exc}")
            return None

    def _prefetch_histories(self, jobs: list):
        """Download daily history for many commodities a few at a time (jobs = [(symbol, futures instrument), ...])."""
        todo = []
        for sym, fut in jobs:
            try:
                futs = self._live_futures(sym)
                chain = [futs[0], fut] if futs and fut["token"] != futs[0]["token"] else [fut]
                key = tuple(str(f["token"]) for f in chain)
                c = self._history_cache.get(key)
                if not (c and time.time() - c[0] < self._history_cache_max_age):
                    todo.append((sym, fut))
            except Exception:
                continue
        if not todo:
            return

        def one(job):
            try:
                self._history_for(*job)
            except Exception:
                pass
        started = time.time()
        with ThreadPoolExecutor(max_workers=CANDLE_WORKERS) as pool:
            list(pool.map(one, todo))
        print(f"[angelone] loaded history for {len(todo)} commodities in {time.time() - started:.0f}s")

    @property
    def stats(self) -> dict:
        return dict(STATS)

    # -- time-of-day volume profile ----------------------------------------
    @staticmethod
    def _minutes(ts: str) -> int:
        """'2026-11-30T15:30:00+05:30' -> minute of the day (15*60+30)."""
        return int(ts[11:13]) * 60 + int(ts[14:16])

    @classmethod
    def curves_from_candles(cls, rows: list, today: str, min_days: int = 5):
        """Turn 15-minute candles [[timestamp, o, h, l, c, volume], ...] into one cumulative-volume curve per COMPLETE earlier day.
        A curve is [(minute_of_day, share_of_that_day's_volume_traded_by_then), ...] starting at (first candle start, 0.0).
        Today's partial day and days that look short (holidays, half sessions) are dropped. Returns a list of curves, or None if fewer than
        `min_days` usable days exist (the caller then keeps the plain volume ratio)."""
        by_day = {}
        for r in rows:
            try:
                by_day.setdefault(str(r[0])[:10], []).append((cls._minutes(str(r[0])), float(r[5] or 0)))
            except (TypeError, ValueError, IndexError):
                continue
        days = {d: sorted(c) for d, c in by_day.items() if d < today}
        if not days:
            return None
        totals = {d: sum(v for _, v in c) for d, c in days.items()}
        counts = {d: len(c) for d, c in days.items()}
        med_total = sorted(totals.values())[len(totals) // 2]
        med_count = sorted(counts.values())[len(counts) // 2]
        curves = []
        for d, c in days.items():
            if totals[d] <= 0 or totals[d] < 0.5 * med_total or counts[d] < 0.8 * med_count:
                continue
            cum, curve = 0.0, [(c[0][0], 0.0)]
            for start, vol in c:
                cum += vol
                curve.append((start + 15, cum / totals[d]))
            curves.append(curve)
        return curves if len(curves) >= min_days else None

    @staticmethod
    def share_at(curves: list, minute: float) -> float:
        """Median over the days of the share of the day's volume traded by `minute` (linear between candle ends)."""
        vals = []
        for curve in curves:
            if minute <= curve[0][0]:
                vals.append(0.0)
            elif minute >= curve[-1][0]:
                vals.append(1.0)
            else:
                for (m0, s0), (m1, s1) in zip(curve, curve[1:]):
                    if m0 <= minute <= m1:
                        vals.append(s0 + (s1 - s0) * (minute - m0) / (m1 - m0) if m1 > m0 else s1)
                        break
        vals.sort()
        return vals[len(vals) // 2] if vals else 1.0

    def _volume_curves(self, symbol: str):
        """Learned curves for a commodity (cached; a failure is cached for 30 minutes so a broken call is not repeated every scan)."""
        hit = self._vol_profile.get(symbol)
        if hit and (hit[1] is not None or time.time() - hit[0] < 1800) and (time.time() - hit[0] < 8 * 3600):
            return hit[1]
        curves = None
        try:
            fut = self._find_equity_or_index_token(symbol)
            now = dt.datetime.now()
            params = {"exchange": EXCHANGE, "symboltoken": fut["token"], "interval": "FIFTEEN_MINUTE",
                      "fromdate": (now - dt.timedelta(days=config.VOLUME_PROFILE_DAYS * 2)).strftime("%Y-%m-%d 09:00"),
                      "todate": now.strftime("%Y-%m-%d %H:%M")}
            resp = _throttled_candle_call(self.smart_api.getCandleData, params)
            curves = self.curves_from_candles(resp.get("data", []) if resp else [], now.date().isoformat(),
                                              config.VOLUME_PROFILE_MIN_DAYS)
            if curves is None:    # a young contract may have too few days: try the nearer one (the shape of a day is the same)
                futs = self._live_futures(symbol)
                if futs and futs[0]["token"] != fut["token"]:
                    params["symboltoken"] = futs[0]["token"]
                    resp = _throttled_candle_call(self.smart_api.getCandleData, params)
                    curves = self.curves_from_candles(resp.get("data", []) if resp else [], now.date().isoformat(),
                                                      config.VOLUME_PROFILE_MIN_DAYS)
        except Exception as exc:
            print(f"[angelone] volume profile for {symbol} unavailable ({exc}) - keeping the plain volume ratio")
        self._vol_profile[symbol] = (time.time(), curves)
        return curves

    def volume_share(self, symbol: str, now: dt.datetime = None):
        """Share (0-1) of a normal day's volume usually traded by now for this commodity, or None if no profile could be learned."""
        if not config.VOLUME_TIME_ADJUST:
            return None
        curves = self._volume_curves(symbol)
        if not curves:
            return None
        now = now or dt.datetime.now()
        return self.share_at(curves, now.hour * 60 + now.minute + now.second / 60)

    # -- snapshots ---------------------------------------------------------
    def preload(self):
        """Download the daily history for every commodity in today's universe, so the first scan is quick. Safe to call
        before the market opens; a no-op for histories already cached."""
        jobs = []
        for sym, _ in self.get_universe():
            try:
                jobs.append((sym, self._find_equity_or_index_token(sym)))
            except Exception:
                pass
        self._prefetch_histories(jobs)
        if config.VOLUME_TIME_ADJUST:
            ok, missing = [], []
            for sym, _ in self.get_universe():
                (ok if self._volume_curves(sym) else missing).append(sym)
            print(f"[angelone] time-of-day volume profile learned for {len(ok)} commodities"
                  + (f"; plain volume ratio kept for {', '.join(missing)}" if missing else ""))

    def get_snapshots(self, universe: list, chain_filter=None) -> list:
        """Fast path: snapshots for the whole universe using batched quote calls. Commodities that fail are skipped, not fatal.
        chain_filter (optional, two-stage scan): function(snapshot without option chain) -> bool. Option quotes are downloaded
        only where it returns True and for commodities we hold; the others get an empty option chain."""
        futs = {}
        for sym, _ in universe:
            try:
                futs[sym] = self._find_equity_or_index_token(sym)
            except Exception as exc:
                print(f"[angelone] skip {sym}: {exc}")

        spot_rows = self._market_data(EXCHANGE, [f["token"] for f in futs.values()])

        plan = []
        for sym, is_index in universe:
            fut = futs.get(sym)
            if not fut:
                continue
            try:
                row = spot_rows.get(str(fut["token"]))
                if row and row.get("ltp"):
                    spot = float(row["ltp"])
                else:   # batch gave nothing for this commodity - fall back to the single call
                    spot = self._get_ltp(EXCHANGE, fut["symbol"], fut["token"])
                nearest, near = self._pick_near_atm(sym, is_index, spot)
            except Exception as exc:
                print(f"[angelone] skip {sym}: {exc}")
                continue
            held = []
            have = {i["token"] for i in near}
            for (hs, hk, ht, he) in self.watch_contracts:
                if hs != sym:
                    continue
                hi = self._find_contract(hs, hk, ht, he)
                if hi and hi["token"] not in have:
                    held.append(hi)
                    have.add(hi["token"])
            plan.append((sym, is_index, fut, spot, nearest, near, held))

        self._prefetch_histories([(sym, fut) for sym, _, fut, *_ in plan])

        def live_volume(fut):
            row_s = spot_rows.get(str(fut["token"])) or {}
            try:
                return int(float(row_s.get("tradeVolume") or 0))
            except (TypeError, ValueError):
                return 0

        # stage 1 -> which commodities need their option chain downloaded
        wanted = set()
        for sym, is_index, fut, spot, nearest, near, held in plan:
            if chain_filter is None or held or any(h[0] == sym for h in self.watch_contracts):
                wanted.add(sym)
                continue
            try:
                hist0 = self._with_live_today(self._get_historical_daily(sym, fut), spot)
                if chain_filter(self._make_snapshot(sym, spot, hist0, [], live_volume=live_volume(fut))):
                    wanted.add(sym)
            except Exception:
                wanted.add(sym)        # when in doubt, download it
        all_tokens = []
        for sym, is_index, fut, spot, nearest, near, held in plan:
            if sym in wanted:
                all_tokens.extend(i["token"] for i in near + held)
        option_rows = self._market_data(EXCHANGE, list(dict.fromkeys(all_tokens))) if all_tokens else {}
        if chain_filter is not None:
            print(f"[angelone] two-stage scan: option chains for {len(wanted)} of {len(plan)} commodities")

        snapshots = []
        for sym, is_index, fut, spot, nearest, near, held in plan:
            try:
                history = self._with_live_today(self._get_historical_daily(sym, fut), spot)
                get_chain = sym in wanted
                chain = self._quotes_from_rows(sym, nearest, near, option_rows) if (near and get_chain) else []
                held_q = self._quotes_from_rows(sym, nearest, held, option_rows) if (held and get_chain) else []
                snap = self._make_snapshot(sym, spot, history, chain, live_volume=live_volume(fut))
                snap.held_quotes = held_q
                snapshots.append(snap)
            except Exception as exc:
                print(f"[angelone] skip {sym}: {exc}")
        self.flush_oi_baseline()
        return snapshots

    @staticmethod
    def _avg_prior_volume(history) -> float:
        """Average daily volume of the 20 days BEFORE today (today's partial candle must not drag the average down)."""
        if history is None or history.empty:
            return 0.0
        vols = history
        if "CH_TIMESTAMP" in vols and str(vols["CH_TIMESTAMP"].iloc[-1]) == dt.date.today().isoformat() and len(vols) > 1:
            vols = vols.iloc[:-1]
        return float(vols["CH_TOT_TRADED_QTY"].tail(20).mean())

    def _make_snapshot(self, symbol, spot, history, option_chain, live_volume=0) -> UnderlyingSnapshot:
        # Today's volume: the LIVE traded volume from the quote when available (the daily candle is cached for hours).
        cached_volume = int(history["CH_TOT_TRADED_QTY"].iloc[-1]) if not history.empty else 0
        return UnderlyingSnapshot(
            symbol=symbol,
            spot=spot,
            prev_close=float(history["CH_PREVIOUS_CLS_PRICE"].iloc[-1]) if not history.empty else spot,
            day_volume=int(live_volume) if live_volume and live_volume > 0 else cached_volume,
            avg_20d_volume=AngelOneDataProvider._avg_prior_volume(history),
            history=history,
            option_chain=option_chain,
            volume_share=self.volume_share(symbol),
        )

    def get_underlying_snapshot(self, symbol: str, is_index: bool = True) -> UnderlyingSnapshot:
        fut = self._find_equity_or_index_token(symbol)
        spot = self._get_ltp(EXCHANGE, fut["symbol"], fut["token"])
        history = self._with_live_today(self._get_historical_daily(symbol, fut), spot)
        option_chain = self._get_option_chain(symbol, is_index, spot)
        self.flush_oi_baseline()
        return self._make_snapshot(symbol, spot, history, option_chain)
