"""
livegates.py
------------
The LIVE gates: reasons to stop an entry alert (decided at the 14 Dec weekly meeting from the 1-11 Dec journal). Pure functions - main.py asks `blocks(...)`
just before an alert is accepted; a blocked signal is paper-traded silently and tagged with the codes returned here (journal field `live_block`).

  time_gate         the clock is at or after LIVE_GATE_LATEST_ENTRY (19:00): 19% of signals reached Target 1 after 19:00 vs 49% before
  room_gate         under LIVE_GATE_MIN_ROOM_PCT room to the next daily level: 1 of 9 intraday calls reached Target 1
  natgas_intraday   an intraday-engine call on Natural Gas: 1 of 7 reached Target 1 (Natgas daily-trend alerts are unaffected)
  fullsize_twin     a full-size contract whose mini twin exists: it duplicated the mini alert at 10x the size
  quality_gate      no breakout with room (quality.py): alerted calls failing it reached Target 1 in 25% of 24 trades (-4.4% each) vs 77% of 13 (+2.9%) for those passing

The other candidate rules (candidate.py) stay in the background. Never raises: a problem here lets the alert through rather than losing it.
"""

import config

TEXT = {
    "time_gate": "entry at or after the 19:00 cut-off",
    "room_gate": "under 0.4% room to the next daily level",
    "natgas_intraday": "intraday-engine call on Natural Gas",
    "fullsize_twin": "full-size contract (its mini twin carries the call)",
    "quality_gate": "no breakout with room (price not beyond yesterday's high/low, or too little room to the next level)",
}


def _minutes(clock):
    h, m = str(clock).split(":")[:2]
    return int(h) * 60 + int(m)


def blocks(context: dict, symbol: str, strategy: str, clock: str) -> list:
    """Codes of the live gates this signal breaks ([] = alert it). strategy: "intraday" or "daily_trend"; clock: "HH:MM" now (IST)."""
    out = []
    try:
        if config.LIVE_GATE_TIME and _minutes(clock) >= _minutes(config.LIVE_GATE_LATEST_ENTRY):
            out.append("time_gate")
        parts = (context or {}).get("score_parts") or {}
        room = parts.get("room_pct") if isinstance(parts, dict) else None
        if config.LIVE_GATE_ROOM and room is not None and room < config.LIVE_GATE_MIN_ROOM_PCT:
            out.append("room_gate")
        if config.LIVE_GATE_NO_INTRADAY_NATGAS and strategy == "intraday" and str(symbol).upper().startswith("NATGAS"):
            out.append("natgas_intraday")
        if config.LIVE_GATE_FULLSIZE_SILENT and str(symbol).upper() in config.LIVE_FULLSIZE_TWINS:
            out.append("fullsize_twin")
        q = parts.get("quality") if isinstance(parts, dict) else None
        if getattr(config, "QUALITY_GATE_LIVE", False) and isinstance(q, dict) and q.get("known") and (set(q.get("fails") or []) & {"room", "beyond"}):
            out.append("quality_gate")      # (the time part of the rule is the time_gate above; an unknown picture never blocks)
    except Exception as exc:                    # never lose an alert to a bug here
        print(f"[livegates] check skipped (not fatal): {exc}")
        return []
    return out
