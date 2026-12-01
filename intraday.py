"""
intraday.py
-----------
The INTRADAY ENGINE: calls for moves that last 20 minutes to an hour, for the two commodities in config.INTRADAY_SYMBOLS (CRUDEOILM, NATGASMINI).

The daily-trend score can only buy WITH the daily trend, so it misses everything shorter than a day. This engine reads the 5-minute candles (and the 15- and
60-minute bars built from them) and runs five independent strategies in each direction. The daily trend is ONE factor of the final score, never a gate.

STRATEGIES (each returns a trigger with a strength of 0-100, or None with a plain-language status of how close it was):
  breakout    momentum breakout: a move of >= impulse_atr x the usual 15-minute range off the last 90 minutes' extreme, with EMAs/VWAP aligned, that has just
              broken the high/low of the previous hour.
  pullback    trend pullback: an established intraday trend (15-minute EMAs, ADX >= 20, +DI/-DI, price on the right side of VWAP) dips back to the 5-minute
              EMA20 or VWAP, RSI cools, and the first bar that resumes the trend appears. The classic "buy the dip in an uptrend".
  levelbreak  level breakout: a fresh close beyond the previous day's high/low or the last 4 hours' range, on a real bar with a volume surge.
  vwapflip    VWAP reclaim: price spent most of the last 90 minutes on one side of VWAP, then closed twice on the other side with the 5-minute EMAs
              crossed and the 15-minute MACD histogram turning - a trend change.
  fade        exhaustion fade: a stretched move AGAINST the daily trend is sold/bought back WITH it (a rally in a daily downtrend that is overbought on the
              5/15-minute picture and shows a rejection bar becomes a put; the mirror becomes a call).

SCORE (0-100) = 40% best trigger (+8 for each further strategy that agrees) + 15% multi-timeframe alignment (5/15/60-minute EMAs, VWAP side and slope)
              + 12% trend strength (ADX) + 10% volume (time-of-day adjusted) + 8% open interest + 15% daily trend (agrees 90 / neutral 55 / against 25),
              minus 10 when there is little room to the next daily level.
VETOES (a call is never given): market too quiet for an option to move; blow-off spike in the last 30 minutes; trend strategies on an extreme RSI;
volume under the floor; open interest pointing the other way; a call AGAINST the daily trend with only one weak trigger.

Everything is plain arithmetic on the candles, so every feature of every call is journalled and the whole thing can be replayed and re-tuned from data.
Pure functions: no API calls, no clock.
"""

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

import config
from indicators import adx, bollinger_z, ema, macd, rsi


@dataclass
class Trigger:
    name: str
    pts: float
    reason: str


@dataclass
class IntradaySignal:
    symbol: str
    bias: str                 # "BULLISH" (buy a call) or "BEARISH" (buy a put)
    score: float
    reasons: list = field(default_factory=list)
    triggers: list = field(default_factory=list)       # names of the strategies that fired
    rsi5: float = 50.0
    atr15: float = 0.0
    counter_trend: bool = False
    stats: dict = field(default_factory=dict)          # every feature behind the call (journalled)


OI_AGREES = {"BULLISH": ("long_buildup", "short_covering"), "BEARISH": ("short_buildup", "long_unwinding")}
OI_AGAINST = {"BULLISH": ("short_buildup", "long_unwinding"), "BEARISH": ("long_buildup", "short_covering")}
LABELS = {"breakout": "Momentum breakout", "pullback": "Trend pullback", "levelbreak": "Level breakout", "vwapflip": "VWAP reclaim",
          "fade": "Exhaustion fade"}


# ---- candles ------------------------------------------------------------------------------------------------------------------
def candle_frame(rows) -> pd.DataFrame:
    """[[timestamp, o, h, l, c, v], ...] (Angel One's candle shape) -> DataFrame indexed by candle start time. Bad rows are dropped."""
    recs = []
    for r in rows or []:
        try:
            recs.append((pd.Timestamp(str(r[0])[:16]), float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5] or 0)))
        except (TypeError, ValueError, IndexError):
            continue
    if not recs:
        return pd.DataFrame(columns=["o", "h", "l", "c", "v"])
    return pd.DataFrame(recs, columns=["t", "o", "h", "l", "c", "v"]).drop_duplicates("t").set_index("t").sort_index()


def resample(df5: pd.DataFrame, rule: str) -> pd.DataFrame:
    if df5.empty:
        return df5
    out = df5.resample(rule).agg({"o": "first", "h": "max", "l": "min", "c": "last", "v": "sum"})
    return out.dropna(subset=["c"])


def to_15m(df5: pd.DataFrame) -> pd.DataFrame:
    return resample(df5, "15min")


def _clamp(x, lo=0.0, hi=100.0):
    return max(lo, min(hi, float(x)))


# ---- features -----------------------------------------------------------------------------------------------------------------
def compute_features(df5: pd.DataFrame, live_price=None):
    """Everything the strategies look at, from the 5-minute candles (several days). None if there is not enough data."""
    df5 = df5.copy()
    if len(df5) < 60:
        return None
    if live_price and live_price > 0:                    # patch the live price into the latest candle so the picture is current
        i = df5.index[-1]
        df5.loc[i, "c"] = float(live_price)
        df5.loc[i, "h"] = max(float(df5.loc[i, "h"]), float(live_price))
        df5.loc[i, "l"] = min(float(df5.loc[i, "l"]), float(live_price))
    today = df5.index[-1].date()
    d5 = df5[df5.index.date == today]
    if len(d5) < config.INTRADAY_MIN_CANDLES_TODAY:
        return None
    df15, df60 = to_15m(df5), resample(df5, "60min")
    if len(df15) < 40:
        return None
    f = {}
    c5, h5, l5, v5 = df5["c"], df5["h"], df5["l"], df5["v"]
    f["last"] = float(c5.iloc[-1])
    # VWAP of today as a series
    tp = (d5["h"] + d5["l"] + d5["c"]) / 3
    cumv = d5["v"].cumsum()
    vwap_s = ((tp * d5["v"]).cumsum() / cumv.replace(0, np.nan)).fillna(tp.expanding().mean())
    f["vwap"] = float(vwap_s.iloc[-1])
    f["vwap_slope"] = float(vwap_s.iloc[-1] - vwap_s.iloc[max(-7, -len(vwap_s))])           # change over the last 30 minutes
    f["closes_today"] = d5["c"].to_numpy()
    f["vwap_series"] = vwap_s.to_numpy()
    f["atr5"] = float((h5 - l5).tail(14).mean())
    rng15 = df15["h"] - df15["l"]
    f["atr15"] = float(rng15.tail(14).mean())
    # The NORMAL range, measured on the 14 bars BEFORE the last 90 minutes: a move must be judged against how the market usually behaves, not against a
    # range that the move itself has just inflated (a vertical bar can double the plain 14-bar average and make a huge move look ordinary).
    base_rng = rng15.iloc[-20:-6]
    f["atr15_base"] = float(base_rng.mean()) if len(base_rng) >= 8 and base_rng.mean() > 0 else f["atr15"]
    f["atr15_pct"] = f["atr15"] / f["last"] * 100 if f["last"] else 0.0
    e9_5, e20_5 = ema(c5, 9), ema(c5, 20)
    f["e5"] = float(e9_5.iloc[-1] - e20_5.iloc[-1])
    f["e5_prev"] = float(e9_5.iloc[-13] - e20_5.iloc[-13])                                 # an hour ago
    f["ema20_5_series"] = e20_5.iloc[-len(d5):].to_numpy()
    c15 = df15["c"]
    f["e15"] = float(ema(c15, 9).iloc[-1] - ema(c15, 20).iloc[-1])
    if len(df60) >= 22:
        c60 = df60["c"]
        f["e60"] = float(ema(c60, 9).iloc[-1] - ema(c60, 20).iloc[-1])
    else:
        f["e60"] = None
    rs5 = rsi(c5)
    f["rsi5"] = float(rs5.iloc[-1])
    f["rsi5_series"] = rs5.to_numpy()
    f["rsi15"] = float(rsi(c15).iloc[-1])
    a, pdi, mdi = adx(df15["h"], df15["l"], df15["c"])
    f["adx15"], f["plus_di"], f["minus_di"] = float(a.iloc[-1]), float(pdi.iloc[-1]), float(mdi.iloc[-1])
    _, _, hist = macd(c15)
    f["macd_hist"], f["macd_hist_prev"] = float(hist.iloc[-1]), float(hist.iloc[-2])
    f["bb_z15"] = float(bollinger_z(c15).iloc[-1])
    f["day_high"], f["day_low"] = float(d5["h"].max()), float(d5["l"].min())
    prior = df5[df5.index.date < today]
    f["prev_high"] = float(prior["h"].iloc[-174:].max()) if len(prior) else None
    f["prev_low"] = float(prior["l"].iloc[-174:].min()) if len(prior) else None
    f["prev_close"] = float(prior["c"].iloc[-1]) if len(prior) else None
    # 90-minute window and the four bars before the current 15-minute bar
    w = df15.tail(6)
    f["win_low"], f["win_high"] = float(w["l"].min()), float(w["h"].max())
    p4 = df15.iloc[-5:-1]
    f["prev4_high"], f["prev4_low"] = (float(p4["h"].max()), float(p4["l"].min())) if len(p4) == 4 else (None, None)
    f["move30"] = float(df15["c"].iloc[-1] - df15["o"].iloc[-2]) if len(df15) >= 2 else 0.0      # net move over the last two 15-minute bars
    # 4-hour range before the last three 5-minute bars
    base = df5.iloc[-51:-3]
    f["donch_high"], f["donch_low"] = (float(base["h"].max()), float(base["l"].min())) if len(base) >= 30 else (None, None)
    # volume surge: the last three 5-minute bars against the twelve before them
    f["vol_surge"] = float(v5.iloc[-3:].mean() / max(v5.iloc[-15:-3].mean(), 1e-9)) if v5.iloc[-15:-3].mean() > 0 else 1.0
    last_bar = df5.iloc[-1]
    prev_bar = df5.iloc[-2]
    f["last_bar"] = (float(last_bar["o"]), float(last_bar["h"]), float(last_bar["l"]), float(last_bar["c"]))
    f["prev_bar"] = (float(prev_bar["o"]), float(prev_bar["h"]), float(prev_bar["l"]), float(prev_bar["c"]))
    f["bar_ranges"] = (float(df5["h"].iloc[-1] - df5["l"].iloc[-1]))
    f["d5_lows"] = d5["l"].to_numpy()
    f["d5_highs"] = d5["h"].to_numpy()
    f["d5_closes"] = d5["c"].to_numpy()
    return f


# ---- strategies ---------------------------------------------------------------------------------------------------------------
def _wick(bar, up: bool):
    """Share of the bar's range that is rejection wick: the UPPER wick when judging a top (up=True), the lower wick for a bottom."""
    o, h, l, c = bar
    rng = max(h - l, 1e-9)
    return (h - max(o, c)) / rng if up else (min(o, c) - l) / rng


def s_breakout(f, up, tune, counter):
    s = 1 if up else -1
    atr = f["atr15_base"]
    need = tune["impulse_atr"] * (1.33 if counter else 1.0)
    if not (s * f["e5"] > 0 and s * f["e15"] > 0 and s * (f["last"] - f["vwap"]) > 0):
        return None, "5/15-minute EMAs and VWAP are not aligned"
    impulse = (f["last"] - f["win_low"]) if up else (f["win_high"] - f["last"])
    imp = impulse / atr
    if imp < need:
        return None, f"aligned, but the 90-minute move is {max(imp, 0):.1f}x the normal range (needs {need:.1f}x)"
    if imp > config.INTRADAY_MAX_IMPULSE_ATR:
        return None, (f"already moved {imp:.1f}x the normal range in 90 minutes - too late for a breakout entry; "
                      f"waiting for a pullback to enter (limit {config.INTRADAY_MAX_IMPULSE_ATR:g}x)")
    if f["prev4_high"] is None:
        return None, "not enough bars"
    broke = f["last"] > f["prev4_high"] if up else f["last"] < f["prev4_low"]
    if not broke:
        return None, f"moved {imp:.1f}x but has not broken the last hour's {'high' if up else 'low'}"
    pts = _clamp(60 + 35 * (imp - need))
    return Trigger("breakout", pts, f"momentum {'up' if up else 'down'}: {impulse:,.1f} points in 90 minutes ({imp:.1f}x the normal 15-minute range), "
                                    f"broke the last hour's {'high' if up else 'low'}"), f"fired ({imp:.1f}x)"


def s_pullback(f, up, tune, counter):
    s = 1 if up else -1
    di_ok = f["plus_di"] > f["minus_di"] if up else f["minus_di"] > f["plus_di"]
    if not (s * f["e15"] > 0 and s * (f["last"] - f["vwap"]) > 0 and f["adx15"] >= 20 and di_ok):
        return None, f"no established {'up' if up else 'down'}trend to pull back in (15-minute ADX {f['adx15']:.0f}, needs 20+ with trend and VWAP aligned)"
    n = 8
    lows, highs = f["d5_lows"][-n - 1:-1], f["d5_highs"][-n - 1:-1]
    ema20 = f["ema20_5_series"][-n - 1:-1]
    vw = f["vwap_series"][-n - 1:-1]
    band = 0.25 * f["atr5"]
    if len(lows) < n:
        return None, "not enough bars today"
    if up:
        touched_ema = bool(np.any(lows <= ema20 + band))
        touched_vwap = bool(np.any(lows <= vw + band))
        structure = float(lows.min()) - f["vwap"] >= -0.5 * f["atr15_base"]
    else:
        touched_ema = bool(np.any(highs >= ema20 - band))
        touched_vwap = bool(np.any(highs >= vw - band))
        structure = f["vwap"] - float(highs.max()) >= -0.5 * f["atr15_base"]
    if not (touched_ema or touched_vwap):
        return None, "trend is intact but price has not pulled back to the 5-minute EMA20 / VWAP"
    rs = f["rsi5_series"][-n - 1:-1]
    rsi_min = float(rs.min()) if up else float(rs.max())
    if (up and rsi_min > 52) or ((not up) and rsi_min < 48):
        return None, "touched the average but momentum never cooled (RSI stayed strong)"
    if not structure:
        return None, "the pullback broke too far through VWAP - trend structure is damaged"
    pb = f["prev_bar"]
    resumed = (f["last"] > pb[1]) if up else (f["last"] < pb[2])
    if not resumed or (f["rsi5"] - rsi_min) * s < 6:
        return None, "pulled back and cooled, waiting for the first bar that resumes the trend"
    pts = 72 + (8 if f["adx15"] >= 25 else 0) + (10 if touched_vwap else 0)
    return Trigger("pullback", _clamp(pts), f"pullback in a {'up' if up else 'down'}trend: touched the "
                                            f"{'VWAP' if touched_vwap else '5-minute EMA20'}, RSI cooled to {rsi_min:.0f}, trend resumed (15-minute ADX {f['adx15']:.0f})"), "fired"


def s_levelbreak(f, up, tune, counter):
    s = 1 if up else -1
    closes = f["d5_closes"]
    if len(closes) < 7:
        return None, "not enough bars today"
    levels = []
    if up:
        if f["prev_high"] is not None:
            levels.append(("the previous day's high", f["prev_high"]))
        if f["donch_high"] is not None:
            levels.append(("the last 4 hours' high", f["donch_high"]))
        broke = [(nm, lv) for nm, lv in levels if f["last"] > lv and float(np.max(closes[-7:-3])) <= lv]
    else:
        if f["prev_low"] is not None:
            levels.append(("the previous day's low", f["prev_low"]))
        if f["donch_low"] is not None:
            levels.append(("the last 4 hours' low", f["donch_low"]))
        broke = [(nm, lv) for nm, lv in levels if f["last"] < lv and float(np.min(closes[-7:-3])) >= lv]
    if not broke:
        return None, f"no fresh break of the previous day's / 4-hour {'high' if up else 'low'}"
    if f["bar_ranges"] < 0.8 * f["atr5"] and abs(f["last_bar"][3] - f["last_bar"][0]) < 0.5 * f["atr5"]:
        return None, "broke a level on a weak bar - waiting for a real one"
    if f["vol_surge"] < 1.3:
        return None, f"broke a level but volume did not surge ({f['vol_surge']:.1f}x)"
    prev_day = any("previous" in nm for nm, _ in broke)
    pts = 66 + (12 if prev_day else 0) + (8 if f["adx15"] >= 20 else 0)
    names = " and ".join(nm for nm, _ in broke)
    return Trigger("levelbreak", _clamp(pts), f"broke {names} with a volume surge ({f['vol_surge']:.1f}x)"), "fired"


def s_vwapflip(f, up, tune, counter):
    s = 1 if up else -1
    closes, vw = f["d5_closes"], f["vwap_series"][-len(f["d5_closes"]):]
    if len(closes) < 20:
        return None, "not enough bars today"
    recent_c, recent_v = closes[-18:], vw[-18:]
    opposite = int(np.sum(s * (recent_c - recent_v) < 0))
    if opposite < 12:
        return None, f"price was not on the other side of VWAP for most of the last 90 minutes ({opposite} of 18 bars)"
    if not (s * (closes[-1] - vw[-1]) > 0 and s * (closes[-2] - vw[-2]) > 0):
        return None, "has not yet closed twice on the new side of VWAP"
    if not (s * f["e5"] > 0 and s * f["e5_prev"] <= 0.1 * f["atr5"]):
        return None, "the 5-minute EMAs have not crossed within the last hour"
    if not (s * f["macd_hist"] > -1e-9 or f["macd_hist"] > f["macd_hist_prev"]):
        return None, "the 15-minute MACD is not turning"
    flipped = s * f["macd_hist"] > 0 >= s * f["macd_hist_prev"]
    pts = 64 + (10 if flipped else 0) + (6 if s * (f["vwap_slope"]) > 0 else 0)
    return Trigger("vwapflip", _clamp(pts), f"trend change: reclaimed VWAP after {opposite} of the last 18 bars on the other side, EMAs crossed"
                                            f"{', MACD flipped' if flipped else ', MACD turning'}"), "fired"


def s_fade(f, up, tune, daily_bias):
    """up=True: buy a CALL after a stretched DROP, but only in a daily UPtrend (buy the dip). up=False: buy a PUT after a stretched RALLY in a daily DOWNtrend."""
    need_daily = "BULLISH" if up else "BEARISH"
    if daily_bias != need_daily:
        return None, f"a fade needs the daily trend to be {need_daily.lower()}"
    stretched = (f["bb_z15"] <= -2.0 or f["rsi15"] <= 30) if up else (f["bb_z15"] >= 2.0 or f["rsi15"] >= 70)
    if not stretched:
        return None, f"not stretched enough to fade (15-minute RSI {f['rsi15']:.0f}, {f['bb_z15']:+.1f} sigma)"
    ext = (f["vwap"] - f["last"]) if up else (f["last"] - f["vwap"])
    if ext < 1.2 * f["atr15_base"]:
        return None, "stretched, but not far enough from VWAP"
    recent = f["rsi5_series"][-6:]                                   # an extreme reading in the last half hour (the rejection itself cools it)
    if (up and float(np.min(recent)) > 28) or ((not up) and float(np.max(recent)) < 72):
        return None, "waiting for the 5-minute RSI to reach an extreme"
    pb, lb = f["prev_bar"], f["last_bar"]
    turning = (lb[3] > pb[1]) if up else (lb[3] < pb[2])
    wick = max(_wick(lb, not up), _wick(pb, not up)) >= 0.45
    if not (turning and wick):
        return None, "stretched, waiting for a rejection bar that turns the move"
    pts = 72 + (8 if abs(f["bb_z15"]) >= 2.0 else 0) + (8 if f["vol_surge"] >= 1.3 else 0)
    return Trigger("fade", _clamp(pts), f"exhaustion {'drop' if up else 'rally'} ({f['bb_z15']:+.1f} sigma, 15-minute RSI {f['rsi15']:.0f}) with a rejection bar, "
                                         f"faded WITH the {need_daily.lower()} daily trend"), "fired"


# ---- composite ----------------------------------------------------------------------------------------------------------------
def alignment_pts(f, up) -> float:
    s = 1 if up else -1
    checks = [s * f["e5"] > 0, s * f["e15"] > 0, s * (f["last"] - f["vwap"]) > 0, s * f["vwap_slope"] > 0]
    if f["e60"] is not None:
        checks.append(s * f["e60"] > 0)
    return 100.0 * sum(checks) / len(checks)


def strength_pts(f, up) -> float:
    base = _clamp((f["adx15"] - 15) / 20 * 100)
    di_ok = f["plus_di"] > f["minus_di"] if up else f["minus_di"] > f["plus_di"]
    return base if di_ok else base * 0.5


def evaluate(symbol, rows5, daily_bias="NEUTRAL", volume_ratio=1.0, oi_signal="unknown", live_price=None, room_pct=None, diag=None, tuning=None):
    """Return the strongest IntradaySignal for this commodity, or None.
      rows5       5-minute candles, several days;  daily_bias  "BULLISH"/"BEARISH"/"NEUTRAL" from the daily-trend score
      volume_ratio  time-of-day-adjusted volume ratio;  oi_signal  the screener's open-interest reading
      live_price  the latest traded price (patched into the last candle);  room_pct  {"up": %, "down": %} to the next daily level, or None
      diag        if given, filled with {"text": plain-language status for /comstatus, "up"/"down": per-strategy status}"""
    tune = dict(config.INTRADAY_DEFAULT_TUNING)
    tune.update(config.INTRADAY_TUNING.get(symbol, {}))
    if tuning:
        tune.update(tuning)
    if diag is not None:
        diag["text"] = "not enough 5-minute candles yet"
    f = compute_features(candle_frame(rows5), live_price)
    if f is None or f["atr15"] <= 0:
        return None
    W = config.INTRADAY_WEIGHTS
    results, notes = [], {"up": {}, "down": {}}
    veto_text = None
    if f["atr15_pct"] < tune["min_atr15_pct"]:
        veto_text = f"market too quiet for an option to move (15-minute range {f['atr15_pct']:.2f}% of price, needs {tune['min_atr15_pct']:.2f}%)"
    for up in (True, False):
        key = "up" if up else "down"
        bias = "BULLISH" if up else "BEARISH"
        counter = (daily_bias == "BEARISH" and up) or (daily_bias == "BULLISH" and not up)
        trig = []
        for fn in (s_breakout, s_pullback, s_levelbreak, s_vwapflip):
            t, status = fn(f, up, tune, counter)
            notes[key][fn.__name__[2:]] = status
            if t:
                trig.append(t)
        t, status = s_fade(f, up, tune, daily_bias)
        notes[key]["fade"] = status
        if t:
            trig.append(t)
        if not trig:
            continue
        # CHASE checks: a breakout or a level break entered after the move has gone vertical, stretched or overbought is a chase. These checks remove only
        # the chasing strategies - a pullback or a VWAP reclaim is an entry AFTER a pause, which is exactly what to wait for once a move has run.
        spike = (f["move30"] if up else -f["move30"]) / f["atr15_base"]
        chase, drop = None, ("breakout", "levelbreak")
        if spike > config.INTRADAY_MAX_SPIKE_ATR:
            chase = f"{key} move is a spike ({spike:.1f}x the normal range in 30 minutes) - not chasing a blow-off; waiting for a pullback"
            drop = ("breakout", "levelbreak", "vwapflip")                    # a reclaim in the middle of a blow-off is a chase as well
        elif (up and f["rsi5"] > config.INTRADAY_RSI_MAX) or ((not up) and f["rsi5"] < 100 - config.INTRADAY_RSI_MAX):
            chase = f"{key} move is overextended (5-minute RSI {f['rsi5']:.0f}); waiting for a pullback"
            drop = ("breakout", "levelbreak", "vwapflip")
        elif abs(f["last"] - f["vwap"]) > config.INTRADAY_MAX_VWAP_ATR * f["atr15_base"]:
            chase = f"{key} move is stretched far from VWAP - not chasing it; waiting for a pullback"
        if chase:
            trig = [t for t in trig if t.name not in drop]
            if not trig:
                results.append(("veto", key, chase))
                continue
        best = max(trig, key=lambda x: x.pts)
        fade_only = all(t.name == "fade" for t in trig)
        # vetoes
        if volume_ratio < tune["min_volume_ratio"]:
            results.append(("veto", key, f"{key} setup ({LABELS[best.name]}) but volume is only {volume_ratio:.1f}x usual (needs {tune['min_volume_ratio']:g}x)"))
            continue
        if oi_signal in OI_AGAINST[bias]:
            results.append(("veto", key, f"{key} setup ({LABELS[best.name]}) but open interest points the other way ({oi_signal.replace('_', ' ')})"))
            continue
        if counter and len(trig) < 2 and best.pts < config.INTRADAY_COUNTER_MIN_TRIGGER:
            results.append(("veto", key, f"{key} setup ({LABELS[best.name]}) goes against the daily trend and only one strategy of strength {best.pts:.0f} agrees "
                                         f"(needs two, or {config.INTRADAY_COUNTER_MIN_TRIGGER})"))
            continue
        # score
        trig_comp = _clamp(best.pts + 8 * (len(trig) - 1))
        align = 70.0 if fade_only else alignment_pts(f, up)          # a fade is against the short-term trend by design: judged on the stretch itself
        strength = strength_pts(f, up) if not fade_only else 60.0
        vol_pts = _clamp((volume_ratio - 1) * 60 + 40)
        oi_pts = 80.0 if oi_signal in OI_AGREES[bias] else 50.0
        daily_pts = 90.0 if daily_bias == bias else (25.0 if counter else 55.0)
        score = (W["trigger"] * trig_comp + W["alignment"] * align + W["strength"] * strength + W["volume"] * vol_pts
                 + W["oi"] * oi_pts + W["daily"] * daily_pts)
        room = (room_pct or {}).get(key)
        low_room = room is not None and room < tune["min_room_pct"]
        if low_room:
            score -= 10
        score = round(score, 1)
        reasons = [t.reason for t in sorted(trig, key=lambda x: -x.pts)]
        if counter:
            reasons.append(f"AGAINST the {daily_bias.lower()} daily trend, so it needed {'two strategies' if len(trig) > 1 else 'a very strong one'} to agree")
        elif daily_bias == bias:
            reasons.append(f"agrees with the {daily_bias.lower()} daily trend")
        if low_room:
            reasons.append(f"little room: the next daily level is only {room:.2f}% away (score reduced)")
        sig = IntradaySignal(symbol=symbol, bias=bias, score=score, reasons=reasons, triggers=[t.name for t in trig],
                             rsi5=round(f["rsi5"], 1), atr15=round(f["atr15"], 3), counter_trend=counter,
                             stats={"strategy": "intraday", "triggers": [t.name for t in trig], "trigger_pts": round(best.pts, 1),
                                    "alignment": round(align, 1), "strength": round(strength, 1), "volume_pts": round(vol_pts, 1),
                                    "oi_pts": oi_pts, "daily_pts": daily_pts, "daily_bias": daily_bias, "counter_trend": bool(counter),
                                    "atr15": round(f["atr15"], 3), "atr15_base": round(f["atr15_base"], 3), "atr15_pct": round(f["atr15_pct"], 3),
                                    "adx15": round(f["adx15"], 1),
                                    "rsi5": round(f["rsi5"], 1), "rsi15": round(f["rsi15"], 1), "bb_z15": round(f["bb_z15"], 2),
                                    "vwap": round(f["vwap"], 3), "last": round(f["last"], 3), "day_high": f["day_high"], "day_low": f["day_low"],
                                    "volume_ratio": round(float(volume_ratio), 2), "oi_signal": oi_signal,
                                    "vol_surge": round(f["vol_surge"], 2), "room_pct": room, "low_room": bool(low_room),
                                    "plan_atr": {"atr15": round(f["atr15"], 3)}})
        results.append(("sig", key, sig))
    sigs = [r[2] for r in results if r[0] == "sig"]
    best = max(sigs, key=lambda x: x.score) if sigs else None
    if veto_text:                                             # the market is too quiet: no call whatever the strategies say
        if diag is not None:
            diag.update(notes)
            diag["text"] = veto_text
        return None
    if best is not None and best.score >= config.INTRADAY_ALERT_SCORE:
        if diag is not None:
            diag.update(notes)
            diag["text"] = f"{'CALL' if best.bias == 'BULLISH' else 'PUT'} SIGNAL ({', '.join(LABELS[t] for t in best.triggers)}), score {best.score:.0f}"
        return best
    if diag is not None:
        diag.update(notes)
        if best is not None:
            diag["text"] = (f"{'call' if best.bias == 'BULLISH' else 'put'} setup ({', '.join(LABELS[t] for t in best.triggers)}) scores "
                            f"{best.score:.0f} of the {config.INTRADAY_ALERT_SCORE:.0f} needed")
        else:
            vetoes = [r[2] for r in results if r[0] == "veto"]
            if vetoes:
                diag["text"] = vetoes[0]
            else:
                # no strategy fired: show how close the best direction is (trend aligned first)
                pick = "up" if (f["e5"] > 0) == (f["e15"] > 0) == (f["last"] > f["vwap"]) and f["e5"] > 0 else "down"
                if not ((f["e5"] > 0) == (f["e15"] > 0) == ((f["last"] > f["vwap"]))):
                    diag["text"] = "no clear intraday direction (5-minute, 15-minute and VWAP disagree)"
                else:
                    st = notes[pick]
                    nearest = [v for v in (st.get("pullback"), st.get("breakout"), st.get("levelbreak")) if v]
                    diag["text"] = f"{pick}side: " + "; ".join(nearest[:2])
    return None


# ---- trade plan for these calls -----------------------------------------------------------------------------------------------
def plan_percentages(entry: float, delta: float, atr15: float):
    """Premium % for the three targets and the stop of an intraday call, sized from the CURRENT 15-minute range: an underlying move of k x atr15 gains about
    delta x k x atr15 of premium. Returns {"t1": %, "t2": %, "t3": %, "sl": %} (all positive numbers)."""
    delta = delta if (delta and 0.1 <= delta <= 0.95) else config.INTRADAY_DEFAULT_DELTA
    k1, k2, k3 = config.INTRADAY_PLAN_ATR
    pct = lambda k: delta * k * atr15 / entry * 100.0
    t1 = _clamp(pct(k1), config.INTRADAY_PLAN_T1_MIN_PCT, config.INTRADAY_PLAN_T1_MAX_PCT)
    t2 = min(max(pct(k2), t1 * 1.7), config.INTRADAY_PLAN_T2_MAX_PCT)
    t2 = max(t2, t1 * 1.2)                                   # always a real step above T1, even when T1 is already near the cap
    t3 = min(max(pct(k3), t2 * 1.5), config.INTRADAY_PLAN_T3_MAX_PCT)
    t3 = max(t3, t2 * 1.15)
    sl = _clamp(pct(config.INTRADAY_PLAN_STOP_ATR), config.INTRADAY_PLAN_STOP_MIN_PCT, config.INTRADAY_PLAN_STOP_MAX_PCT)
    return {"t1": round(t1, 1), "t2": round(t2, 1), "t3": round(t3, 1), "sl": round(sl, 1)}
