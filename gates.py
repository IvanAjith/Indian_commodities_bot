"""
gates.py
--------
Common-sense checks that a call must pass in addition to its score. Shared by the live bot (main.py) and the nightly rule lab (rule_lab.py), so
"what the live rules would have done" is replayed with exactly the same logic.
"""

import config


def intraday_agrees(ctx, option_type: str) -> bool:
    """Does the 15-minute picture support this trade? A call needs the 15-minute EMA9 above EMA20 AND the price above the day's VWAP; a put the
    reverse. `ctx` is provider.get_intraday_context(). FAILS OPEN: with no data (None, or a field missing) it returns True, so a data hiccup never
    blocks a call - it only stops calls the data clearly contradicts."""
    if not getattr(config, "REQUIRE_INTRADAY_AGREE", False) or not ctx:
        return True
    want_up = option_type == "CE"
    ema_up, above = ctx.get("ema_up_15m"), ctx.get("above_vwap")
    if ema_up is not None and bool(ema_up) != want_up:
        return False
    if above is not None and bool(above) != want_up:
        return False
    return True


def intraday_disagreement(ctx, option_type: str) -> str:
    """Human-readable reason when intraday_agrees() is False ('' when it agrees)."""
    if intraday_agrees(ctx, option_type):
        return ""
    want = "bullish" if option_type == "CE" else "bearish"
    bits = []
    if ctx.get("ema_up_15m") is not None and bool(ctx["ema_up_15m"]) != (option_type == "CE"):
        bits.append(f"15-minute EMA9 {'above' if ctx['ema_up_15m'] else 'below'} EMA20")
    if ctx.get("above_vwap") is not None and bool(ctx["above_vwap"]) != (option_type == "CE"):
        bits.append(f"price {'above' if ctx['above_vwap'] else 'below'} the day's average (VWAP)")
    return f"a {want} trade but " + " and ".join(bits)
