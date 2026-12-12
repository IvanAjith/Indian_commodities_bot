"""
candidate.py
------------
CANDIDATE RULES - background only. Nothing here changes an alert, an entry or an exit.

The 12 Dec weekly review found patterns in 64 distinct signals (alerted + silent, 1-11 Dec). This module writes them down as explicit rules, tags every journal row
with what the rules WOULD have done, and gives the weekly review the numbers to compare live vs candidate on the SAME trades:

  time_gate      the entry was at or after 19:00 (IST)            - 19% reached Target 1 after 19:00 vs 49% before
  room_gate      under 0.4% room to the next daily level           - 1 of 9 intraday calls reached Target 1
  trend_against  the 15-minute trend was against the trade         - 7 of 39 non-winners had it, 0 of 25 winners
  volume_floor   a daily-trend breakout on volume under 1.2x       - 56% reached T1 with 1.2x+, and the weak-volume ones lost 20k
  natgas_intraday  an intraday-engine call on Natural Gas          - 1 of 7 reached Target 1 (Natgas daily-trend alerts are unaffected)

and, for the trade watch's momentum exit:

  momexit_defer  the exit fired while the premium was down less than 7% AND the trade had been open under 30 minutes - the candidate would have held on.
                 (The follow-up of every early exit says what holding would have paid; see paper_trader.follow_up.)

Pure functions over a journal row (a dict) - safe to call on history as well as on new rows. Every caller wraps these in try/except: a failure here must never stop
trading.
"""

import config

RULES = ("time_gate", "room_gate", "trend_against", "volume_floor", "natgas_intraday")
RULE_TEXT = {
    "time_gate": "entered at or after 19:00",
    "room_gate": "under 0.4% room to the next daily level",
    "trend_against": "15-minute trend against the trade",
    "volume_floor": "daily-trend breakout on volume under 1.2x",
    "natgas_intraday": "intraday-engine call on Natural Gas",
}


def _minutes(clock):
    try:
        h, m = str(clock).split(":")[:2]
        return int(h) * 60 + int(m)
    except Exception:
        return None


def blocked_by(row: dict) -> list:
    """Which candidate rules the row breaks (empty list = the candidate rules would have kept it)."""
    out = []
    t = _minutes(row.get("entry_clock"))
    if t is not None and t >= (_minutes(config.CANDIDATE_LATEST_ENTRY) or 1140):
        out.append("time_gate")
    parts = row.get("score_parts") if isinstance(row.get("score_parts"), dict) else {}
    room = parts.get("room_pct")
    if room is not None and room < config.CANDIDATE_MIN_ROOM_PCT:
        out.append("room_gate")
    if "intraday_against" in (row.get("risk_codes") or []):
        out.append("trend_against")
    if (row.get("strategy") == "daily_trend" and row.get("variant") != "index_regime"
            and row.get("volume_ratio") is not None and row["volume_ratio"] < config.CANDIDATE_DAILY_MIN_VOLUME):
        out.append("volume_floor")
    if config.CANDIDATE_NO_INTRADAY_NATGAS and row.get("strategy") == "intraday" and str(row.get("symbol", "")).startswith("NATGAS"):
        out.append("natgas_intraday")
    return out


def verdict(row: dict) -> dict:
    b = blocked_by(row)
    return {"version": config.CANDIDATE_VERSION, "would_alert": not b, "blocked_by": b}


def momexit_defer(loss_pct, minutes_open) -> bool:
    """Would the candidate momentum-exit rule have held on? loss_pct: the premium's change since entry in % (negative = losing)."""
    if loss_pct is None or minutes_open is None:
        return False
    return loss_pct > -config.CANDIDATE_MOMEXIT_MIN_LOSS_PCT and minutes_open < config.CANDIDATE_MOMEXIT_MIN_MINUTES
