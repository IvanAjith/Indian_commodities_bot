"""
market_calendar.py
------------------
MCX trading-holiday lookup, used ONLY for the "market closed" notice. It is deliberately NOT used to decide whether the bot trades:
the bot checks live data for that (see AngelOneDataProvider.traded_today), so a wrong or missing entry here can never stop a real
trading day.

MCX has no stable public holiday API, so the list is a file you maintain: market_holidays.json. MCX often closes only ONE of its two
EXCHANGE sessions (morning 09:00-17:00, evening 17:00-23:30 - not the bot's three sessions), so an entry is either

    "2026-12-25": "Christmas"                                              # whole day closed
    "2026-08-15": {"reason": "Independence Day", "closed": ["morning"]}    # only the morning session closed (evening open)
    "2026-11-09": {"reason": "Diwali Muhurat", "closed": ["evening"]}      # only the evening session closed

Copy the dates from mcxindia.com -> Market Updates -> Circulars -> "Trading holidays" each December. Keys starting with "_" are ignored.
"""

import json
import os
import datetime as dt

HOLIDAY_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "market_holidays.json")
SESSIONS = ("morning", "evening")


def _from_file(path: str = HOLIDAY_FILE) -> dict:
    """{'YYYY-MM-DD': {'reason': str, 'closed': ['morning', 'evening']}} - plain-string entries mean both sessions closed."""
    if not os.path.exists(path):
        return {}
    with open(path) as f:
        data = json.load(f)
    out = {}
    for k, v in data.items():
        if k.startswith("_"):
            continue
        if isinstance(v, dict):
            closed = [s for s in v.get("closed", list(SESSIONS)) if s in SESSIONS] or list(SESSIONS)
            out[k] = {"reason": str(v.get("reason") or "Exchange holiday"), "closed": closed}
        else:
            out[k] = {"reason": str(v or "Exchange holiday"), "closed": list(SESSIONS)}
    return out


def load_holidays() -> tuple:
    """Returns (holidays, source_label)."""
    h = _from_file()
    return h, ("market_holidays.json" if h else "no holiday data")


def closed_sessions(day: dt.date, holidays: dict) -> list:
    """Sessions that are closed on `day` (weekends: both)."""
    if day.weekday() >= 5:
        return list(SESSIONS)
    return list(holidays.get(day.isoformat(), {}).get("closed", []))


def is_trading_day(day: dt.date, holidays: dict) -> bool:
    """True if at least one MCX session trades that day."""
    return len(closed_sessions(day, holidays)) < len(SESSIONS)


def next_trading_day(after: dt.date, holidays: dict) -> dt.date:
    d = after + dt.timedelta(days=1)
    for _ in range(15):
        if is_trading_day(d, holidays):
            return d
        d += dt.timedelta(days=1)
    return d
