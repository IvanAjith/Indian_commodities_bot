"""
screener.py
-----------
Scores every symbol in the universe on a handful of signals and ranks them.
Nothing here promises a winning trade - it's a rules-based filter to narrow
~40 stocks down to a shortlist worth looking at, same as a human scanning a
watchlist by hand would, just faster and unemotional.

Score components (each 0-100, then weighted-averaged):
  - momentum:      RSI + EMA9/EMA20 crossover direction & distance
  - volume_spike:  today's volume vs 20-day average
  - oi_buildup:    option OI change lining up with price direction
                    (long buildup = price up + OI up -> bullish conviction;
                     short buildup = price down + OI up -> bearish conviction)
  - iv_percentile: prefer moderate-to-high IV (options have room to move)
                    but flag extreme IV (>90th pct) as "expensive/event risk"
"""

from dataclasses import dataclass, field

import pandas as pd

from indicators import ema, rsi, iv_percentile
from data_fetcher import UnderlyingSnapshot
import triggers as trig
import levels as levels_mod
import config


@dataclass
class ScreenResult:
    symbol: str
    bias: str            # "BULLISH", "BEARISH", or "NEUTRAL"
    score: float          # 0-100 composite
    spot: float
    rsi_value: float
    volume_ratio: float
    oi_signal: str        # e.g. "long_buildup", "short_buildup", "unwinding"
    iv_pct: float
    trigger_reasons: list  # human-readable technical triggers that fired
    notes: str
    parts: dict = field(default_factory=dict)   # score breakdown: mom, vol, oi, iv, penalty, bonus (for the journal / rule lab)
    trend: dict = field(default_factory=dict)   # DAILY trend strength (information for the journal / rule lab, not scored)


def _momentum_score(closes: pd.Series) -> tuple[float, str, float]:
    if len(closes) < 25:
        return 50.0, "NEUTRAL", 50.0
    r = rsi(closes).iloc[-1]
    e9 = ema(closes, 9).iloc[-1]
    e20 = ema(closes, 20).iloc[-1]
    trend_up = e9 > e20
    if r >= config.RSI_BULLISH_MIN and trend_up:
        bias = "BULLISH"
        score = min(100.0, 50 + (r - config.RSI_BULLISH_MIN) * 2)
    elif r <= config.RSI_BEARISH_MAX and not trend_up:
        bias = "BEARISH"
        score = min(100.0, 50 + (config.RSI_BEARISH_MAX - r) * 2)
    else:
        bias = "NEUTRAL"
        score = 40.0
    return score, bias, float(r)


def _volume_score(day_volume: int, avg_20d: float, share=None) -> tuple:
    """(score 0-100, ratio, raw ratio). With config.VOLUME_TIME_ADJUST and a learned `share` (the fraction of a normal day's volume usually traded
    by now, see AngelOneDataProvider.volume_share) the ratio compares today's volume SO FAR with what is usual BY THIS TIME OF DAY; otherwise it is the
    plain volume / 20-day average. The adjusted ratio is capped (config.VOLUME_RATIO_CAP) and the share has a floor, so it can never be inflated."""
    if avg_20d <= 0:
        return 50.0, 1.0, 1.0
    raw = day_volume / avg_20d
    if getattr(config, "VOLUME_TIME_ADJUST", False) and share:
        ratio = day_volume / (avg_20d * max(share, config.VOLUME_PROFILE_MIN_SHARE))
        ratio = min(ratio, config.VOLUME_RATIO_CAP)
    else:
        ratio = raw
    score = min(100.0, max(0.0, (ratio - 1) * 60 + 40))
    return score, ratio, raw


def _oi_signal(snapshot: UnderlyingSnapshot, bias_hint: str) -> tuple:
    """(signal, points, info). info = {"oi_change_pct", "oi_base"} of the at-the-money leg the signal came from (for the journal)."""
    sig, pts, info = _oi_signal_inner(snapshot, bias_hint)
    return sig, pts, info


def _oi_signal_inner(snapshot: UnderlyingSnapshot, bias_hint: str) -> tuple:
    # Use ATM strike OI change as a proxy for "where the crowd is positioned".
    if not snapshot.option_chain:
        return "unknown", OI_SCORE_UNKNOWN, {}
    atm = min(snapshot.option_chain, key=lambda q: abs(q.strike - snapshot.spot))
    same_strike_legs = [q for q in snapshot.option_chain if q.strike == atm.strike]
    ce = next((q for q in same_strike_legs if q.option_type == "CE"), None)
    pe = next((q for q in same_strike_legs if q.option_type == "PE"), None)
    price_up = snapshot.spot >= snapshot.prev_close

    def thr(q):   # a whole day's change (vs yesterday's last reading) needs a bigger move than a few hours' change (vs the first reading today)
        return config.MIN_OI_CHANGE_PCT_PREV_CLOSE if getattr(q, "oi_base", "session") == "prev_close" else config.MIN_OI_CHANGE_PCT

    def info_of(q):
        return {"oi_change_pct": round(float(q.oi_change_pct), 2), "oi_base": getattr(q, "oi_base", "session")} if q else {}

    if ce and ce.oi_change_pct >= thr(ce) and price_up:
        sig, pts, info = "long_buildup", OI_SCORE_MAX, info_of(ce)
    elif pe and pe.oi_change_pct >= thr(pe) and not price_up:
        sig, pts, info = "short_buildup", OI_SCORE_MAX, info_of(pe)
    elif ce and ce.oi_change_pct <= -thr(ce) and not price_up:
        sig, pts, info = "long_unwinding", 55.0, info_of(ce)
    elif pe and pe.oi_change_pct <= -thr(pe) and price_up:
        sig, pts, info = "short_covering", 55.0, info_of(pe)
    else:
        return "flat", 45.0, info_of(ce or pe)
    # The OI points only count when the OI agrees with the trade (a bullish setup with put build-up, or a bearish one with
    # call build-up, no longer earns the full credit).
    if getattr(config, "OI_DIRECTION_AWARE", False) and not oi_agrees(sig, bias_hint) and bias_hint in ("BULLISH", "BEARISH"):
        return sig, 45.0, info
    return sig, pts, info


def oi_agrees(oi_signal: str, bias: str) -> bool:
    """True if this open-interest reading points the same way as the trade (bullish: call build-up / short covering;
    bearish: put build-up / long unwinding)."""
    if bias == "BULLISH":
        return oi_signal in ("long_buildup", "short_covering")
    if bias == "BEARISH":
        return oi_signal in ("short_buildup", "long_unwinding")
    return False


# composite weights (single source of truth for screen_symbol and needs_option_chain)
W_MOM, W_VOL, W_OI, W_IV = 0.40, 0.20, 0.30, 0.10
OI_SCORE_UNKNOWN, OI_SCORE_MAX = 50.0, 80.0   # no option chain -> 50; the best case (long/short build-up) -> 80


def needs_option_chain(snapshot: UnderlyingSnapshot, margin: float = 1.0) -> bool:
    """Two-stage scan, stage 1: can this symbol still reach WATCHLIST_MIN_SCORE once its option-chain (OI) part is known?
    `snapshot` has no option chain, so its score uses a neutral OI part (50). The real OI part is at most 80, which adds at most
    W_OI * (80 - 50) = 9 points, plus the continuation bonus (which also needs agreeing OI). So a symbol whose chain-less score is
    below the floor minus that uplift can never reach the watch/alert band, and downloading its option quotes would be wasted.
    A neutral (no clear trend) symbol never alerts either."""
    r = screen_symbol(snapshot)
    if r.bias == "NEUTRAL":
        return False
    floor = (config.WATCHLIST_MIN_SCORE   # (silent tracking below it is best-effort in two-stage scans; full scans see everything)
             - W_OI * (OI_SCORE_MAX - OI_SCORE_UNKNOWN) - max(config.CONTINUATION_BONUS, 0.0) - margin)
    return r.score >= floor


def screen_symbol(snapshot: UnderlyingSnapshot) -> ScreenResult:
    closes = pd.Series(pd.to_numeric(
        snapshot.history.get("CH_CLOSING_PRICE", pd.Series(dtype=float)), errors="coerce"
    )).dropna()

    mom_score, bias, r = _momentum_score(closes)
    share = getattr(snapshot, "volume_share", None)
    vol_score, vol_ratio, vol_raw = _volume_score(snapshot.day_volume, snapshot.avg_20d_volume, share)
    oi_sig, oi_score, oi_info = _oi_signal(snapshot, bias)

    ivs = pd.Series([q.iv for q in snapshot.option_chain if q.iv])
    atm_iv = ivs.mean() if not ivs.empty else 0.0
    iv_pct = iv_percentile(atm_iv, ivs) if not ivs.empty else 50.0
    iv_score = 70.0 if 30 <= iv_pct <= 85 else 45.0

    composite = (
        W_MOM * mom_score +
        W_VOL * vol_score +
        W_OI * oi_score +
        W_IV * iv_score
    )

    trigger_reasons = []
    extra_notes = []
    stretched = False
    applied_penalty = applied_bonus = 0.0
    if bias in ("BULLISH", "BEARISH"):
        trigger_reasons = trig.collect_triggers(snapshot.history, bullish=(bias == "BULLISH"))
        if vol_ratio >= config.MIN_VOLUME_SPIKE_RATIO:
            trigger_reasons.append(f"volume {vol_ratio:.1f}x the usual for this time of day" if (share and config.VOLUME_TIME_ADJUST)
                                   else f"volume {vol_ratio:.1f}x the 20-day average")
        if oi_sig in ("long_buildup", "short_buildup") and (oi_agrees(oi_sig, bias) or not config.OI_DIRECTION_AWARE):
            trigger_reasons.append(f"options OI shows {oi_sig.replace('_', ' ')}")
        elif oi_sig in ("long_buildup", "short_buildup", "long_unwinding", "short_covering") and config.OI_DIRECTION_AWARE:
            extra_notes.append(f"OI ({oi_sig.replace('_', ' ')}) points against this trade - no OI credit")

        # stretched trend: lower the score (stocks only)
        is_idx = snapshot.symbol.upper() in {x.upper() for x in config.INDEX_UNIVERSE}
        stretched = (bias == "BULLISH" and r >= config.STRETCHED_RSI_HIGH) or (bias == "BEARISH" and r <= config.STRETCHED_RSI_LOW)
        if stretched and not is_idx and config.STRETCHED_RSI_PENALTY:
            composite -= config.STRETCHED_RSI_PENALTY
            applied_penalty = float(config.STRETCHED_RSI_PENALTY)
            extra_notes.append(f"RSI {r:.0f} is stretched (-{config.STRETCHED_RSI_PENALTY:g})")
        # continuation: strong same-direction move today + agreeing OI build-up + trend not stretched
        if snapshot.prev_close and config.CONTINUATION_BONUS and not stretched:
            move = (snapshot.spot / snapshot.prev_close - 1) * 100 * (1 if bias == "BULLISH" else -1)
            if move >= config.CONTINUATION_MIN_MOVE_PCT and oi_sig in ("long_buildup", "short_buildup") and oi_agrees(oi_sig, bias):
                composite += config.CONTINUATION_BONUS
                applied_bonus = float(config.CONTINUATION_BONUS)
                trigger_reasons.append(f"strong {move:+.1f}% move today in this direction with agreeing open interest")

    notes = []
    if vol_ratio < config.MIN_VOLUME_SPIKE_RATIO:
        notes.append("volume unremarkable")
    if oi_sig in ("flat", "unknown"):
        notes.append("no clear OI conviction")
    if bias == "NEUTRAL":
        notes.append("no clean trend")
    notes.extend(extra_notes)

    trend = {}
    try:
        if len(closes) >= 21:
            e9v, e20v = float(ema(closes, 9).iloc[-1]), float(ema(closes, 20).iloc[-1])
            last = float(closes.iloc[-1])
            trend = {"ema_gap_pct": round((e9v / e20v - 1) * 100, 2), "price_vs_ema9_pct": round((last / e9v - 1) * 100, 2),
                     "day_move_pct": round((snapshot.spot / snapshot.prev_close - 1) * 100, 2) if snapshot.prev_close else None}
            trend["levels"] = levels_mod.key_levels(snapshot.history, snapshot.spot)
    except Exception:
        trend = {}
    return ScreenResult(
        symbol=snapshot.symbol,
        bias=bias,
        score=round(max(0.0, min(100.0, composite)), 1),
        spot=snapshot.spot,
        rsi_value=round(r, 1),
        volume_ratio=round(vol_ratio, 2),
        oi_signal=oi_sig,
        iv_pct=round(iv_pct, 1),
        trigger_reasons=trigger_reasons,
        notes="; ".join(notes) if notes else "clean setup",
        trend=trend,
        parts={"mom": round(float(mom_score), 2), "vol": round(float(vol_score), 2), "oi": float(oi_score),
               "iv": float(iv_score), "penalty": applied_penalty, "bonus": applied_bonus,
               "vol_ratio_raw": round(float(vol_raw), 2), "vol_share": (round(float(share), 3) if share else None), **oi_info},
    )


def rank_universe(snapshots: list[UnderlyingSnapshot], top_n: int = None) -> list[ScreenResult]:
    top_n = top_n or config.TOP_N_SIGNALS_PER_DAY
    results = [screen_symbol(s) for s in snapshots]
    # Only keep directional (non-neutral) ideas that clear the quality floor -
    # deliberately does NOT force-fill up to top_n with mediocre setups just
    # to have something to show. Some scans will legitimately return nothing.
    directional = [r for r in results
                   if r.bias != "NEUTRAL" and r.score >= config.MIN_SIGNAL_SCORE]
    directional.sort(key=lambda r: r.score, reverse=True)
    return directional[:top_n]


def watchlist_candidates(snapshots: list[UnderlyingSnapshot]) -> list[ScreenResult]:
    """Symbols with a real directional bias that haven't (yet) cleared
    MIN_SIGNAL_SCORE - a lighter-weight heads-up tier, meant to fire a scan
    cycle or two before (if ever) a symbol crosses into a full buy signal.
    Not a promise that a signal is coming, just an early "worth watching"."""
    results = [screen_symbol(s) for s in snapshots]
    watch = [r for r in results
             if r.bias != "NEUTRAL" and config.WATCHLIST_MIN_SCORE <= r.score < config.ALERT_SCORE]
    watch.sort(key=lambda r: r.score, reverse=True)
    return watch
