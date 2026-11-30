"""
diagnose_angelone.py
--------------------
RUN THIS FIRST on a machine with your Angel One credentials in the environment (the four MCX_ANGELONE_* variables - NOT the NSE bot's ANGELONE_* names):

    python diagnose_angelone.py              # all configured commodities
    python diagnose_angelone.py CRUDEOIL     # just one

The MCX data layer (angelone_provider.py) was written from Angel One's documented API and from the NSE version that was verified
live; it has NOT yet been run against a live MCX login. This script prints the real thing so you can check each assumption:

  1. the MCX futures and option rows in the instrument master (instrumenttype, symbol, expiry, strike, lotsize),
  2. the strike scale (strike x 100 like NSE, or plain) that the bot detected,
  3. which futures contract the bot uses as the "spot" price and which option expiry it picked,
  4. a quote for the future and for the ATM call/put (field names: ltp, opnInterest, tradeVolume),
  5. daily candles (how many rows - the bot needs about 30 - and whether the stitched history looks continuous),
  6. the 15-minute candle call and the "did MCX trade today" check.

Paste anything that looks wrong (or a "FAILED" line) back so the provider can be fixed before a real session.
"""

import sys
import json
import datetime as dt

import config
import isolation
import angelone_provider as ap


def show(title, obj, limit=1400):
    text = json.dumps(obj, indent=2, default=str) if not isinstance(obj, str) else obj
    print(f"\n--- {title} ---\n{text[:limit]}{' ...' if len(text) > limit else ''}")


def main():
    isolation.refuse_during_nse_hours("this diagnostic")   # it logs in to Angel One: never during the NSE bot's hours
    names = [a.upper() for a in sys.argv[1:]] or ap.commodity_names()
    print("Logging in to Angel One ...")
    p = ap.AngelOneDataProvider()
    print(f"Instrument master: {len(p.instruments)} rows; MCX commodities with futures: {len(p._fut_index)}, with options: {len(p._opt_index)}")
    show("MCX names that have OPTIONS in the master", sorted(p._opt_index))
    show("MCX names that have FUTURES in the master", sorted(p._fut_index))
    types = sorted({(i.get("instrumenttype"), i.get("exch_seg")) for i in p.instruments if i.get("exch_seg") == "MCX"})
    show("instrumenttype values seen on MCX", types)

    for name in names:
        print(f"\n==================== {name} ====================")
        futs, opts = p._fut_index.get(name, []), p._opt_index.get(name, [])
        if not futs or not opts:
            print(f"FAILED: {name} has {len(futs)} futures and {len(opts)} option rows in the instrument master - check the spelling "
                  f"against the names listed above.")
            continue
        show("first 3 futures rows", futs[:3])
        show("first 4 option rows", opts[:4])
        try:
            expiry, fut = p._underlying_for(name)
            print(f"nearest option expiry: {expiry}; underlying future used: {fut['symbol']} (token {fut['token']}, expiry {fut['expiry']})")
            fq = p._market_data(ap.EXCHANGE, [fut["token"]]).get(str(fut["token"]))
            show("getMarketData FULL for the future (look for ltp, tradeVolume, opnInterest)", fq or "NO ROW RETURNED")
            spot = float(fq["ltp"]) if fq and fq.get("ltp") else p._get_ltp(ap.EXCHANGE, fut["symbol"], fut["token"])
            print(f"spot (futures LTP): {spot}")
            scale = p._scale(name, spot)
            print(f"strike scale detected: strike / {scale:g}   (median raw strike "
                  f"{sorted(p._raw_strike(i) for i in opts)[len(opts)//2]:g}, spot {spot:g})")
            expiry, near = p._pick_near_atm(name, True, spot)
            print(f"{len(near)} near-ATM option rows for expiry {expiry}: "
                  + ", ".join(sorted(f"{i['symbol']}(lot {i.get('lotsize')})" for i in near))[:600])
            rows = p._market_data(ap.EXCHANGE, [i["token"] for i in near])
            chain = p._quotes_from_rows(name, expiry, near, rows)
            for q in sorted(chain, key=lambda q: (q.option_type, q.strike)):
                print(f"   {q.option_type} {q.strike:>10g}  ltp {q.ltp:>9.2f}  oi {q.oi:>8}  vol {q.volume:>8}  lot {q.lot_size}")
            if not chain:
                print("FAILED: no option quotes came back - check the option 'symbol'/'token' fields above.")
        except Exception as exc:
            print(f"FAILED: {type(exc).__name__}: {exc}")
            continue
        try:
            hist = p._history_for(name, fut)
            print(f"daily history rows: {len(hist)} (bot wants >= {p.MIN_HISTORY_ROWS}); first {hist['CH_TIMESTAMP'].iloc[0]} last {hist['CH_TIMESTAMP'].iloc[-1]}"
                  if len(hist) else "FAILED: no daily candles returned")
            if len(hist):
                print(hist.tail(3).to_string())
        except Exception as exc:
            print(f"FAILED daily candles: {exc}")
        ctx = p.get_intraday_context(name)
        print("15-minute context:", ctx if ctx else "unavailable (needs >= 21 candles in the last 5 days)")

    print(f"\ntraded_today() -> {p.traded_today()}   (True during a trading day once MCX has opened; None = could not tell)")
    print(f"API calls made: {p.stats}")


if __name__ == "__main__":
    main()
