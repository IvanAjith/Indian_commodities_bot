"""
check_session_isolation.py
--------------------------
Answers ONE question before the MCX bot ever goes live next to the NSE bot: does a second Angel One login (same client code) knock the
first login out? It logs in twice with the MCX credentials, then checks that the FIRST session still works.

    python check_session_isolation.py

IMPORTANT - run it only when the NSE bot is NOT running (a weekend, or outside about 09:10-15:15 IST on weekdays). Logging in with an
account that a live bot is using is exactly what this project must never risk. This script touches no order, no position, no Telegram.

What it can and cannot tell you: it uses the MCX API key for both logins, so it shows whether a new login on the same CLIENT invalidates an
older one. Whether Angel One counts rate limits per API key or per client cannot be tested safely from here - that is why the bot also
requires its own API key and paces its calls gently (1.5 s apart, one candle download at a time).
"""

import angelone_provider as ap


def login(label):
    from SmartApi import SmartConnect
    import pyotp
    c = ap._require_credentials()
    api = SmartConnect(c["api_key"])
    s = api.generateSession(c["client_code"], c["pin"], pyotp.TOTP(c["totp_secret"]).now())
    if not s or not s.get("status"):
        raise SystemExit(f"{label}: login failed: {s}")
    print(f"{label}: logged in")
    return api


def works(api, label):
    try:
        r = api.ltpData("NSE", "SBIN-EQ", "3045")
        ok = bool(r and r.get("status"))
    except Exception as exc:
        print(f"{label}: call FAILED ({exc})")
        return False
    print(f"{label}: call {'ok' if ok else 'FAILED: ' + str(r)}")
    return ok


if __name__ == "__main__":
    a = login("session A")
    assert works(a, "session A (before B logs in)")
    b = login("session B (second login, same client)")
    a_ok, b_ok = works(a, "session A (after B logged in)"), works(b, "session B")
    print()
    if a_ok and b_ok:
        print("RESULT: a second login did NOT knock the first one out. Two bots on one client can coexist (still keep separate API keys).")
    else:
        print("RESULT: a second login INTERFERES with the first. Do NOT run the MCX bot on the same Angel One client as the NSE bot - "
              "use a different Angel One login for the MCX bot.")
