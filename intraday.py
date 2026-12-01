"""
intraday.py
-----------
The INTRADAY MOMENTUM signal: a second source of calls, independent of the daily trend.

Why it exists: the daily-trend bot only buys calls in a daily uptrend and puts in a daily downtrend, so a bounce inside a downtrend (crude and natural gas
on 1 Dec 2026) can never produce a call. This module reads the 5-minute picture of the underlying future and gives a call when the market is clearly
moving up RIGHT NOW (or a put when it is clearly moving down), whatever the daily trend says. Such a call is labelled INTRADAY MOMENTUM and, when it goes
against the daily trend, COUNTER-TREND, and it must clear a higher bar.

A call (the put is the exact mirror) needs ALL of:
  1. trend      - 5-minute EMA9 above EMA20, 15-minute EMA9 above EMA20, and price above today's VWAP;
  2. impulse    - price is at least INTRADAY_IMPULSE_ATR x the usual 15-minute range above the lowest low of the last 90 minutes
                  (INTRADAY_IMPULSE_ATR_COUNTER when it goes against the daily trend);
  3. breakout   - the last close is above the highest high of the four 15-minute bars before the current one (a real higher high, not a drift);
  4. not chased - no blow-off: the last 30 minutes moved no more than INTRADAY_MAX_SPIKE_ATR x the usual range, price is within INTRADAY_MAX_VWAP_ATR x the
                  usual range of VWAP, and the 5-minute RSI is not beyond INTRADAY_RSI_MAX;
  5. activity   - volume is at least INTRADAY_MIN_VOLUME_RATIO of what is usual by this time of day;
  6. open interest does not point against the trade.
Then a 0-100 score (impulse 35%, trend/extremes 25%, volume 20%, open interest 20%) must reach INTRADAY_ALERT_SCORE. Everything here is plain arithmetic on
the candles, so it can be replayed on the journal and tuned from data. Pure functions, no API calls.
"""

from dataclasses import dataclass, field

import pandas as pd

import config
from indicators import ema, rsi


@dataclass
class IntradaySignal:
    symbol: str
    bias: str                 # "BULLISH" (buy a call) or "BEARISH" (buy a put)
    score: float
    reasons: list = field(default_factory=list)
    rsi5: float = 50.0
    impulse_atr: float = 0.0  # the impulse in units of the usual 15-minute range
    atr15: float = 0.0
    vwap: float = 0.0
    counter_trend: bool = False
    stats: dict = field(default_factory=dict)


OI_AGREES = {"BULLISH": ("long_buildup", "short_covering"), "BEARISH": ("short_buildup", "long_unwinding")}
OI_AGAINST = {"BULLISH": ("short_buildup", "long_unwinding"), "BEARISH": ("long_buildup", "short_covering")}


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
    df = pd.DataFrame(recs, columns=["t", "o", "h", "l", "c", "v"]).drop_duplicates("t").set_index("t").sort_index()
    return df


def to_15m(df5: pd.DataFrame) -> pd.DataFrame:
    """Aggregate 5-minute candles to 15-minute bars (bars start on :00/:15/:30/:45, as MCX candles do)."""
    if df5.empty:
        return df5
    out = df5.resample("15min").agg({"o": "first", "h": "max", "l": "min", "c": "last", "v": "sum"})
    return out.dropna(subset=["c"])


def _clamp(x, lo=0.0, hi=100.0):
    return max(lo, min(hi, x))


def evaluate(symbol: str, rows5, daily_bias: str = "NEUTRAL", volume_ratio: float = 1.0, oi_signal: str = "unknown", diag: dict = None):
    """Return the strongest IntradaySignal for this commodity, or None. `rows5` are 5-minute candles (several days, so the EMAs have history);
    `daily_bias` is the daily-trend bias ("BULLISH"/"BEARISH"/"NEUTRAL"); `volume_ratio` the time-of-day-adjusted volume ratio; `oi_signal` the
    screener's open-interest reading. `diag`, if given, is filled with {"text": plain-language reason why there is no call (how far the closest
    direction got), "up"/"down": the same per direction} for the /comstatus scoreboard."""
    fails = {}
    if diag is not None:
        diag["text"] = "not enough 5-minute candles yet"
    df5 = candle_frame(rows5)
    if len(df5) < 40:
        return None
    today = df5.index[-1].date()
    d5_today = df5[df5.index.date == today]
    if len(d5_today) < config.INTRADAY_MIN_CANDLES_TODAY:
        return None
    df15 = to_15m(df5)
    if len(df15) < 22:
        return None
    last = float(df5["c"].iloc[-1])
    c5, c15 = df5["c"], df15["c"]
    e5 = ema(c5, 9).iloc[-1] - ema(c5, 20).iloc[-1]
    e15 = ema(c15, 9).iloc[-1] - ema(c15, 20).iloc[-1]
    tp = (d5_today["h"] + d5_today["l"] + d5_today["c"]) / 3
    vol = d5_today["v"].sum()
    vwap = float((tp * d5_today["v"]).sum() / vol) if vol > 0 else float(tp.mean())
    atr15 = float((df15["h"] - df15["l"]).tail(14).mean())
    if atr15 <= 0:
        return None
    rsi5 = float(rsi(c5).iloc[-1])
    win = df15.tail(6)                                   # the last 90 minutes
    prev4 = df15.iloc[-5:-1]                             # the four bars before the current one
    day_high, day_low = float(d5_today["h"].max()), float(d5_today["l"].min())
    prior = df5[df5.index.date < today]
    prev_high = float(prior["h"].iloc[-174:].max()) if len(prior) else None     # about the previous day (174 five-minute candles = 14.5 h)
    prev_low = float(prior["l"].iloc[-174:].min()) if len(prior) else None

    best = None
    for up in (True, False):
        bias = "BULLISH" if up else "BEARISH"
        word = "up" if up else "down"
        counter = (daily_bias == "BEARISH" and up) or (daily_bias == "BULLISH" and not up)
        # 1 trend
        if not ((e5 > 0) == up and (e15 > 0) == up and ((last > vwap) == up)):
            fails[bias] = (1, f"5-minute trend {'up' if e5 > 0 else 'down'}, 15-minute {'up' if e15 > 0 else 'down'}, price "
                              f"{'above' if last > vwap else 'below'} VWAP - not aligned for a {'call' if up else 'put'}")
            continue
        # 2 impulse
        impulse = (last - float(win["l"].min())) if up else (float(win["h"].max()) - last)
        imp = impulse / atr15
        need = config.INTRADAY_IMPULSE_ATR_COUNTER if counter else config.INTRADAY_IMPULSE_ATR
        if imp < need:
            fails[bias] = (2, f"{'up' if up else 'down'} trend is aligned but the move is only {max(imp, 0):.1f}x the usual 15-minute range (needs {need:g}x)")
            continue
        # 3 breakout
        if len(prev4) < 4:
            continue
        broke = last > float(prev4["h"].max()) if up else last < float(prev4["l"].min())
        if not broke:
            fails[bias] = (3, f"{'up' if up else 'down'} move of {imp:.1f}x range has not yet broken the last hour's {'high' if up else 'low'}")
            continue
        # 4 not chased
        last30 = float(df15["c"].iloc[-1]) - float(df15["o"].iloc[-2]) if len(df15) >= 2 else 0.0      # net move over the last two 15-minute bars
        spike = (last30 if up else -last30) / atr15
        if spike > config.INTRADAY_MAX_SPIKE_ATR:
            fails[bias] = (4, f"{'up' if up else 'down'} move is a spike ({spike:.1f}x the usual range in 30 minutes) - not chasing a blow-off")
            continue
        if abs(last - vwap) > config.INTRADAY_MAX_VWAP_ATR * atr15:
            fails[bias] = (4, f"{'up' if up else 'down'} move is stretched ({abs(last - vwap) / atr15:.1f}x range from VWAP) - not chasing it")
            continue
        if (up and rsi5 > config.INTRADAY_RSI_MAX) or ((not up) and rsi5 < 100 - config.INTRADAY_RSI_MAX):
            fails[bias] = (4, f"{'up' if up else 'down'} move is overextended (5-minute RSI {rsi5:.0f}) - not chasing it")
            continue
        # 5 activity
        if volume_ratio < config.INTRADAY_MIN_VOLUME_RATIO:
            fails[bias] = (5, f"{'up' if up else 'down'} move qualifies but volume is only {volume_ratio:.1f}x usual (needs {config.INTRADAY_MIN_VOLUME_RATIO:g}x)")
            continue
        # 6 open interest
        if oi_signal in OI_AGAINST[bias]:
            fails[bias] = (6, f"{'up' if up else 'down'} move qualifies but open interest points the other way ({oi_signal.replace('_', ' ')})")
            continue
        # score
        impulse_pts = _clamp(60 + 35 * (imp - need))     # exactly the required move = 60 points; each extra unit of range adds 35
        near_extreme = (last >= day_high - 0.25 * atr15) if up else (last <= day_low + 0.25 * atr15)
        beyond_prev = (prev_high is not None and last > prev_high) if up else (prev_low is not None and last < prev_low)
        trend_pts = 70 + (15 if near_extreme else 0) + (15 if beyond_prev else 0)
        volume_pts = _clamp((volume_ratio - 1) * 60 + 40)
        oi_pts = 80.0 if oi_signal in OI_AGREES[bias] else 45.0
        score = round(0.35 * impulse_pts + 0.25 * trend_pts + 0.20 * volume_pts + 0.20 * oi_pts, 1)
        reasons = [
            f"intraday momentum {word}: price moved {impulse:,.1f} {word} in 90 minutes, {imp:.1f}x the usual 15-minute range",
            f"5-minute and 15-minute EMA9 {'above' if up else 'below'} EMA20, price {'above' if up else 'below'} the day's average (VWAP {vwap:,.1f})",
            f"broke the recent {'high' if up else 'low'} of the last hour",
        ]
        if near_extreme:
            reasons.append(f"at the day's {'high' if up else 'low'}")
        if beyond_prev:
            reasons.append(f"beyond the previous day's {'high' if up else 'low'}")
        if counter:
            reasons.append(f"COUNTER-TREND: the daily trend is {daily_bias.lower()}, so this needed a bigger move ({need:g}x)")
        sig = IntradaySignal(symbol=symbol, bias=bias, score=score, reasons=reasons, rsi5=round(rsi5, 1), impulse_atr=round(imp, 2),
                             atr15=round(atr15, 2), vwap=round(vwap, 2), counter_trend=counter,
                             stats={"impulse": round(impulse, 2), "impulse_atr": round(imp, 2), "atr15": round(atr15, 2), "vwap": round(vwap, 2),
                                    "rsi5": round(rsi5, 1), "day_high": day_high, "day_low": day_low, "near_extreme": bool(near_extreme),
                                    "beyond_prev_day": bool(beyond_prev), "counter_trend": bool(counter), "daily_bias": daily_bias,
                                    "volume_ratio": round(float(volume_ratio), 2), "oi_signal": oi_signal})
        if best is None or sig.score > best.score:
            best = sig
        if sig.score < config.INTRADAY_ALERT_SCORE:
            fails[bias] = (7, f"{'up' if up else 'down'} move qualifies but scores {sig.score:.0f} of the {config.INTRADAY_ALERT_SCORE:.0f} needed")
    if best is not None and best.score >= config.INTRADAY_ALERT_SCORE:
        if diag is not None:
            diag["text"] = f"CALL SIGNAL: {best.reasons[0]}" if best.bias == "BULLISH" else f"PUT SIGNAL: {best.reasons[0]}"
        return best
    if diag is not None and fails:
        level, text = max(fails.values(), key=lambda t: t[0])
        diag["text"] = text
    elif diag is not None:
        diag["text"] = "no clear intraday direction"
    return None
