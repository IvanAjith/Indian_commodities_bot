"""
confirm.py
----------
CONFIRMATION SCORE. Five yes/no checks of how hard the market is already trending in the trade's direction, read from the 15-minute picture the bot already
collects (nothing new is fetched):

  trend_15m    the 15-minute EMA9 is on the trade's side of EMA20
  strong_15m   ... and by at least CONFIRM_MIN_EMA_GAP_15M %
  beyond_vwap  price is at least CONFIRM_MIN_VWAP_DIST % beyond VWAP, on the trade's side
  day_move     the day's move so far, in the trade's direction, is at least CONFIRM_MIN_DAY_MOVE %
  near_extreme price sits in the top (calls) / bottom (puts) fifth of today's range

On the 1-16 Dec journal (daily-trend engine, 33 trades) 5 of 5 confirmations reached Target 1 in 89% of cases, 4 of 5 in 80%, 0-2 in 14-38%; the existing score
ranked the same trades at AUC 0.56 against 0.84 for the count. The bonus is CONFIRM_POINTS_EACH x (count - CONFIRM_NEUTRAL), clamped, added to the daily-trend
score. (The intraday engine already has its own trigger/alignment parts and is not touched.)

Pure functions over the same dicts the journal stores (`intraday`, `trend_daily`), so history can be re-scored too.
"""

import config

FLAGS = ("trend_15m", "strong_15m", "beyond_vwap", "day_move", "near_extreme")
TEXT = {
    "trend_15m": "the 15-minute trend agrees",
    "strong_15m": "the 15-minute trend is strong",
    "beyond_vwap": "price is well beyond VWAP in the trade's direction",
    "day_move": "a strong move today in the trade's direction",
    "near_extreme": "price is near the day's extreme in the trade's direction",
}


def evaluate(bullish: bool, intraday: dict, trend: dict) -> dict:
    """{"known": bool, "flags": {name: bool}, "count": int, "bonus": float}. known=False (no bonus) when the 15-minute picture is missing."""
    i = intraday or {}
    t = trend or {}
    if not i or i.get("ema_up_15m") is None or not i.get("last"):
        return {"known": False, "flags": {}, "count": 0, "bonus": 0.0}
    s = 1.0 if bullish else -1.0
    flags = {f: False for f in FLAGS}
    flags["trend_15m"] = bool(i["ema_up_15m"]) == bool(bullish)
    e9, e20 = i.get("ema9_15m"), i.get("ema20_15m")
    if e9 and e20:
        flags["strong_15m"] = s * (e9 / e20 - 1) * 100 >= config.CONFIRM_MIN_EMA_GAP_15M
    if i.get("vwap"):
        flags["beyond_vwap"] = s * (i["last"] / i["vwap"] - 1) * 100 >= config.CONFIRM_MIN_VWAP_DIST
    move = t.get("day_move_pct")
    if move is not None:
        flags["day_move"] = s * move >= config.CONFIRM_MIN_DAY_MOVE
    hi, lo = i.get("day_high"), i.get("day_low")
    if hi and lo and hi > lo:
        pos = (i["last"] - lo) / (hi - lo) if bullish else (hi - i["last"]) / (hi - lo)
        flags["near_extreme"] = pos >= config.CONFIRM_MIN_RANGE_POS
    count = sum(1 for v in flags.values() if v)
    bonus = max(config.CONFIRM_MIN_BONUS, min(config.CONFIRM_MAX_BONUS, config.CONFIRM_POINTS_EACH * (count - config.CONFIRM_NEUTRAL)))
    return {"known": True, "flags": flags, "count": count, "bonus": round(bonus, 2)}


def row_v2(row: dict):
    """Score v2 of a stored journal row (daily-trend engine only): (score + bonus, count) - or None when it does not apply or the picture is missing."""
    if row.get("strategy") != "daily_trend" or row.get("variant") == "index_regime" or not row.get("score"):
        return None
    ev = evaluate(row.get("option_type") == "CE", row.get("intraday"), row.get("trend_daily"))
    if not ev["known"]:
        return None
    return round(row["score"] + ev["bonus"], 1), ev["count"]
