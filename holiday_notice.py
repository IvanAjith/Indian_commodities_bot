"""
holiday_notice.py
-----------------
Run by .github/workflows/holiday-notice.yml at about 23:45 IST. If tomorrow is a weekday on which MCX is closed for the whole day -
or for one of its two sessions - sends a Telegram message saying why and when trading resumes. Sends nothing on normal days.

    python holiday_notice.py            # tomorrow, based on today's IST date
    python holiday_notice.py 2026-12-24 # pretend "today" is this date (test)
"""

import sys
import datetime as dt

import market_calendar as mc
from telegram_notifier import send_telegram_message

SESSION_TIMES = {"morning": "MCX morning session (09:00-17:00)", "evening": "MCX evening session (17:00-23:30)"}


def build_message(today: dt.date, holidays: dict, source: str):
    tomorrow = today + dt.timedelta(days=1)
    if tomorrow.weekday() >= 5:
        return None                      # weekend - nothing to announce
    entry = holidays.get(tomorrow.isoformat())
    if not entry:
        return None
    closed = entry["closed"]
    if len(closed) >= len(mc.SESSIONS):
        resume = mc.next_trading_day(tomorrow, holidays)
        return (
            f"\U0001F3D6️ <b>MCX closed tomorrow</b>\n"
            f"{tomorrow:%A, %d %b %Y} - holiday: <b>{entry['reason']}</b>\n\n"
            f"No signals tomorrow; the bot will stay idle.\n"
            f"Next trading day: {resume:%A, %d %b}.\n"
            f"<i>Source: {source}</i>"
        )
    open_s = [s for s in mc.SESSIONS if s not in closed]
    return (
        f"\U0001F3D6️ <b>MCX partly closed tomorrow</b>\n"
        f"{tomorrow:%A, %d %b %Y} - <b>{entry['reason']}</b>\n\n"
        f"Closed: {', '.join(SESSION_TIMES[s] for s in closed)}.\n"
        f"Open: {', '.join(SESSION_TIMES[s] for s in open_s)}. "
        f"The bot checks live data and stands down by itself while MCX is closed; open positions stay saved for the next session.\n"
        f"<i>Source: {source}</i>"
    )


def main():
    today = dt.date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else dt.date.today()
    holidays, source = mc.load_holidays()
    print(f"[holiday_notice] today={today} source={source} entries={len(holidays)}")
    msg = build_message(today, holidays, source)
    if msg:
        print(msg)
        send_telegram_message(msg)
    else:
        print("[holiday_notice] tomorrow is a normal trading day (or a weekend) - nothing to send.")


if __name__ == "__main__":
    main()
