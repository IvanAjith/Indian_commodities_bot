"""
tradewatch.py
-------------
TRADE WATCH: keeps judging an OPEN call after it has been given - is the move favouring us, or has the momentum gone?

An alert is only the entry. This module re-reads the 5-minute picture of the underlying every minute (the same features the entry engine uses, see
intraday.compute_features) and says, in the direction of the trade:

  FAVORING   the move is working: momentum aligned with the trade, premium progressing. The bot says NOTHING (no noise while a trade is going well).
  WATCH      the move is not as expected / momentum is slowing: the bot says so, says what it is waiting for and at what level it will tell you to exit.
  EXIT       the idea has failed (the market turned through VWAP with the EMAs flipped, a profit was given back, there was no follow-through in time, or
             the momentum collapsed): "exit now to protect capital". The paper account follows this advice, so the journal measures it.

HEALTH (0-100) = 35% trend alignment (5/15/60-minute EMAs, VWAP side and slope) + 30% recent momentum (last 15 minutes' net move and RSI slope, in the
trade's direction) + 35% progress (how far the premium is towards Target 1; being past Target 1 counts as 80).

EXIT rules (any one):
  E1  the market closed on the wrong side of VWAP twice in a row AND the 5-minute EMAs flipped against the trade AND the premium is at least 2% under entry;
  E2  a peak gain of at least 5% was given back by 70% or more AND the 5-minute EMAs have flipped against the trade;
  E3  70% of the time-stop window has passed without Target 1, progress is under a quarter of the way to Target 1 and health is under 45 (no follow-through);
  E4  health under 25 while the premium is under entry.
WATCH when health is under 55, or 40% of the window has passed with little progress, or the 5-minute EMAs are against the trade, or price is on the wrong side
of VWAP while the trade is losing.

Pure functions: no API calls, no clock (the caller passes `now`).
"""

from dataclasses import dataclass, field
import datetime as dt

import numpy as np

import config
import intraday


@dataclass
class Assessment:
    state: str                          # "FAVORING" | "WATCH" | "EXIT" | "UNKNOWN"
    health: float = 0.0
    reasons: list = field(default_factory=list)
    wait_for: str = ""                  # what the bot is waiting for (WATCH)
    exit_if: str = ""                   # the level at which it will tell you to exit (WATCH)
    exit_reason: str = ""               # why to exit now (EXIT)
    exit_level: float = None            # underlying level used in exit_if
    rule: str = ""                      # which exit rule fired (E1..E4), kept in the journal so the review can see which one exits too early
    facts: dict = field(default_factory=dict)


def _clamp(x, lo=0.0, hi=100.0):
    return max(lo, min(hi, float(x)))


def assess(rows5, option_type: str, entry: float, premium: float, peak: float, opened_at, now, target1: float, t1_done: bool = False,
           time_stop_min: float = None, live_price: float = None, delta: float = None) -> Assessment:
    """How is this open call doing? rows5: 5-minute candles of the underlying; option_type "CE"/"PE"; entry/premium/peak: option prices; opened_at and
    now: datetimes; target1: the Target 1 price; t1_done: Target 1 already reached."""
    up = option_type == "CE"
    s = 1 if up else -1
    f = intraday.compute_features(intraday.candle_frame(rows5), live_price)
    if f is None or entry <= 0:
        return Assessment("UNKNOWN", reasons=["not enough data to judge the trade yet"])
    time_stop_min = config.INTRADAY_TIME_STOP_MINUTES if time_stop_min is None else time_stop_min
    delta = delta if (delta and 0.1 <= delta <= 0.95) else config.INTRADAY_DEFAULT_DELTA
    if isinstance(opened_at, str):
        opened_at = dt.datetime.fromisoformat(opened_at)
    elapsed = max((now - opened_at).total_seconds() / 60.0, 0.0)
    frac_t = (elapsed / time_stop_min) if (time_stop_min and not t1_done) else 0.0

    gain = (premium - entry) / entry
    peak_gain = (max(peak, premium) - entry) / entry
    t1_gain = max((target1 - entry) / entry, 1e-6)
    progress = gain / t1_gain                                           # 1.0 = Target 1
    progress_pts = 80.0 if t1_done else _clamp(50 + 50 * progress)

    closes = f["d5_closes"]
    atr5 = max(f["atr5"], 1e-9)
    m3 = s * (closes[-1] - closes[-4]) / atr5 if len(closes) >= 4 else 0.0           # net move of the last 15 minutes, in 5-minute ranges
    rs = f["rsi5_series"]
    rsi_slope = s * (rs[-1] - rs[-4]) if len(rs) >= 4 else 0.0
    mom_pts = _clamp(0.6 * (50 + 25 * m3) + 0.4 * (50 + 2.5 * rsi_slope))
    align = intraday.alignment_pts(f, up)
    health = round(0.35 * align + 0.30 * mom_pts + 0.35 * progress_pts, 1)

    vw = f["vwap_series"][-len(closes):]
    wrong_vwap_2 = len(closes) >= 2 and all(s * (closes[-k] - vw[-k]) < 0 for k in (1, 2))
    wrong_vwap_1 = s * (closes[-1] - vw[-1]) < 0
    ema_against = s * f["e5"] < 0
    losing = gain < 0

    facts = {"health": health, "alignment": round(align, 1), "momentum": round(mom_pts, 1), "progress": round(progress, 2), "gain_pct": round(gain * 100, 2),
             "peak_gain_pct": round(peak_gain * 100, 2), "minutes": round(elapsed, 1), "window_used": round(frac_t, 2),
             "ema5_against": bool(ema_against), "vwap_wrong_side": bool(wrong_vwap_1), "vwap": round(f["vwap"], 3), "last": round(f["last"], 3)}

    # --- exit rules ---
    if wrong_vwap_2 and ema_against and gain <= -0.02:
        return Assessment("EXIT", health, exit_reason="the market has turned against the trade: it closed back through VWAP twice and the 5-minute EMAs flipped",
                          facts=facts, rule="E1")
    if peak_gain >= 0.05 and gain <= peak_gain * 0.3 and ema_against:
        return Assessment("EXIT", health, exit_reason=f"most of the profit has been given back (peak +{peak_gain * 100:.0f}%, now {gain * 100:+.0f}%) "
                                                      f"and the 5-minute momentum has flipped against the trade", facts=facts, rule="E2")
    if (not t1_done) and frac_t >= 0.7 and progress < 0.25 and health < 45:
        return Assessment("EXIT", health, exit_reason=f"no follow-through: {elapsed:.0f} minutes in and the premium is still {progress * 100:.0f}% of the way to Target 1 "
                                                      f"with weak momentum - not waiting for the time stop", facts=facts, rule="E3")
    if health < 25 and losing:
        return Assessment("EXIT", health, exit_reason="the momentum has collapsed while the trade is losing", facts=facts, rule="E4")

    # --- watch / favouring ---
    reasons = []
    if health < 55:
        reasons.append(f"momentum is weak (health {health:.0f}/100)")
    if ema_against:
        reasons.append("the 5-minute EMAs have turned against the trade")
    if wrong_vwap_1 and losing:
        reasons.append("price is back on the wrong side of VWAP")
    if (not t1_done) and frac_t >= 0.4 and progress < 0.3:
        reasons.append(f"{elapsed:.0f} minutes in and the premium has made little progress towards Target 1")
    if reasons:
        swing = float(np.min(f["d5_lows"][-6:])) if up else float(np.max(f["d5_highs"][-6:]))
        level = min(f["vwap"], swing) if up else max(f["vwap"], swing)
        prem_at = premium - delta * abs(f["last"] - level)          # the premium falls about delta x the distance to that level
        stop_at = (opened_at + dt.timedelta(minutes=time_stop_min)) if (time_stop_min and not t1_done) else None
        wait = (f"waiting for price to recover {'above' if up else 'below'} VWAP ({f['vwap']:,.1f})"
                + (f" or Target 1, until the time stop at {stop_at:%H:%M}" if stop_at else ""))
        exit_if = (f"if a 5-minute bar closes {'below' if up else 'above'} {level:,.1f} (premium about ₹{max(prem_at, 0):,.1f}), exit")
        return Assessment("WATCH", health, reasons=reasons, wait_for=wait, exit_if=exit_if, exit_level=level, facts=facts)
    return Assessment("FAVORING", health, reasons=["the move is working"], facts=facts)
