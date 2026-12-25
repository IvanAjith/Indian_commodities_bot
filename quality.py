"""
quality.py
----------
BREAKOUT-WITH-ROOM rule (decided at the 26 Dec weekly analysis of the 1-24 Dec journal, 140 Crude/Natgas trades). A signal qualifies when ALL of these hold:

  room     there is at least QUALITY_MIN_ROOM_PCT % to the next daily level in the trade's direction (room_up_pct for a call, room_down_pct for a put)
  beyond   price is already beyond YESTERDAY'S extreme in the trade's direction: above the previous day's high for a call, below its low for a put
           (at least QUALITY_MIN_BEYOND_PCT %)
  time     it is before LIVE_GATE_LATEST_ENTRY (19:00)

Evidence (in-sample, so flattering): 26 trades with room >= 0.3 -> 77% reached Target 1, +7.5% per trade; with room >= 0.4 -> 16 trades, 88%, +8.7%. Leave-one-day-out
(pick the rule on 17 days, apply it to the 18th): 26 trades, +3.9% to +5.1% per trade against -2.2% for taking every signal; a shuffled-outcome test matched that
in 2.7% of tries. The Dec 12-24 hold-out alone: 11 trades, 64%, +3.4%. It did NOT carry to gold/silver (4 trades), so those are left out of the promotions.

Both the strict room (live) and the loose room (QUALITY_LOOSE_ROOM_PCT, background) are recorded, so history can be re-scored either way. Pure functions over the
same dicts the journal stores (`intraday`, `trend_daily`). Never raises: missing data gives known=False, and an unknown signal is never blocked by this rule.
"""

import config


def _minutes(clock) -> int:
    h, m = str(clock).split(":")[:2]
    return int(h) * 60 + int(m)


def evaluate(bullish: bool, intraday: dict, trend: dict, clock: str = None) -> dict:
    """{"known", "passes", "passes_loose", "fails", "room_pct", "beyond_pct", "before_cutoff"}.
    known=False when the 15-minute picture, yesterday's range or the room figure is missing (then nothing is blocked or promoted by this rule)."""
    i = intraday or {}
    t = trend or {}
    out = {"known": False, "passes": False, "passes_loose": False, "fails": [], "room_pct": None, "beyond_pct": None, "before_cutoff": None}
    try:
        last = i.get("last")
        edge = i.get("prev_high") if bullish else i.get("prev_low")
        lv = t.get("levels") or {}
        room = lv.get("room_up_pct" if bullish else "room_down_pct")
        if not last or not edge or room is None:
            return out
        beyond = ((last / edge - 1) if bullish else (edge / last - 1)) * 100
        out["room_pct"] = round(float(room), 2)
        out["beyond_pct"] = round(beyond, 2)
        if clock:
            out["before_cutoff"] = _minutes(clock) < _minutes(config.LIVE_GATE_LATEST_ENTRY)
        out["known"] = True
        fails = []
        if room < config.QUALITY_MIN_ROOM_PCT:
            fails.append("room")
        if beyond < config.QUALITY_MIN_BEYOND_PCT:
            fails.append("beyond")
        if out["before_cutoff"] is False:
            fails.append("time")
        out["fails"] = fails
        out["passes"] = not fails
        loose = [f for f in fails if f != "room"] + (["room"] if room < config.QUALITY_LOOSE_ROOM_PCT else [])
        out["passes_loose"] = not loose
    except Exception:
        return {"known": False, "passes": False, "passes_loose": False, "fails": [], "room_pct": None, "beyond_pct": None, "before_cutoff": None}
    return out


def row_q(row: dict, loose: bool = False):
    """The rule on a stored journal row: True/False, or None when its 15-minute picture, yesterday's range or room is missing. The time test uses the row's entry_clock."""
    ev = evaluate(row.get("option_type") == "CE", row.get("intraday"), row.get("trend_daily"), row.get("entry_clock"))
    if not ev["known"]:
        return None
    return ev["passes_loose"] if loose else ev["passes"]


TEXT = {
    "room": "under {room}% room to the next daily level",
    "beyond": "price is not beyond yesterday's high/low",
    "time": "entry at or after the cut-off",
}


def why_not(ev: dict) -> str:
    return "; ".join(TEXT[f].format(room=config.QUALITY_MIN_ROOM_PCT) for f in ev.get("fails", []) if f in TEXT)


def why(ev: dict, bullish: bool) -> str:
    """Plain-language reason line for an alert that qualified by this rule."""
    side = "above yesterday's high" if bullish else "below yesterday's low"
    return (f"breakout with room: price is {side} by {abs(ev['beyond_pct']):.2f}% with {ev['room_pct']:.2f}% room to the next level, "
            f"before the {config.LIVE_GATE_LATEST_ENTRY} cut-off")
