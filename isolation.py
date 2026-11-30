"""
isolation.py
------------
This bot shares three things with the NSE trading bot on purpose: the Angel One API key, the Angel One login and the Telegram bot/chat.
That is safe ONLY because the two never run at the same time, so the rule is enforced in code, not just by the schedule:

    on weekdays this bot refuses to log in, scan or send anything between NSE_QUIET_WINDOW (09:00-15:20 IST) - the NSE bot's hours.

What is kept apart regardless: the repository, workflows, runners, concurrency group, journal branch and secrets (copies, named MCX_*).
The NSE repo is never read or written.
"""

import datetime as dt

import config


def in_nse_hours(now: dt.datetime = None) -> bool:
    """True on a weekday between config.NSE_QUIET_WINDOW[0] and [1] (IST wall-clock)."""
    now = now or dt.datetime.now()
    if now.weekday() >= 5:
        return False
    lo, hi = config.NSE_QUIET_WINDOW
    return lo <= now.strftime("%H:%M") < hi


def refuse_during_nse_hours(what: str = "the MCX bot") -> None:
    """Exit quietly (status 0, no Telegram message, no Angel One login) if it is currently the NSE bot's time."""
    if in_nse_hours():
        lo, hi = config.NSE_QUIET_WINDOW
        raise SystemExit(f"[isolation] It is inside the NSE bot's hours ({lo}-{hi} IST, weekdays): {what} will not log in or send "
                         f"anything now, so the NSE bot is never disturbed. Try again after {hi}.")
