"""
Offline checks of the MCX data layer (no login needed): a synthetic instrument master and a fake Angel One API stand in for the real
ones. Run:  python -m unittest test_mcx_provider -v

These prove the LOGIC (futures chosen for an option expiry, strike scale detection, history stitching, two-stage scan, held-contract
pricing). They cannot prove Angel One's real field names - run diagnose_angelone.py for that.
"""
import datetime as dt
import unittest

import pandas as pd

import angelone_provider as ap
import config

TODAY = dt.date.today()


def d(days):
    return (TODAY + dt.timedelta(days=days)).strftime("%d%b%Y").upper()


def make_master(scale):
    """CRUDEOIL: futures expiring in +20 and +50 days, options expiring in +10 and +40 days; GOLDM futures only (no options)."""
    rows, tok = [], [1000]

    def add(**kw):
        tok[0] += 1
        base = {"token": str(tok[0]), "exch_seg": "MCX", "lotsize": "100", "name": "CRUDEOIL"}
        base.update(kw)
        rows.append(base)
    add(symbol=f"CRUDEOIL{d(20)}FUT", expiry=d(20), instrumenttype="FUTCOM", strike="-1.000000")
    add(symbol=f"CRUDEOIL{d(50)}FUT", expiry=d(50), instrumenttype="FUTCOM", strike="-1.000000")
    for exp in (10, 40):
        for k in range(5500, 6200, 50):
            for ot in ("CE", "PE"):
                add(symbol=f"CRUDEOIL{d(exp)}{k}{ot}", expiry=d(exp), instrumenttype="OPTFUT", strike=f"{k * scale:.6f}")
    add(symbol=f"GOLDM{d(25)}FUT", expiry=d(25), instrumenttype="FUTCOM", name="GOLDM", lotsize="10", strike="-1.000000")
    rows.append({"token": "9", "exch_seg": "NFO", "symbol": "NIFTY26DEC25800CE", "name": "NIFTY", "expiry": d(5),
                 "instrumenttype": "OPTIDX", "strike": "2580000.0"})   # must be ignored
    return rows


class FakeApi:
    def __init__(self, master, spot_by_token):
        self.master, self.spot = master, spot_by_token
        self.calls = []

    def getMarketData(self, mode, exch_tokens):
        (exch, tokens), = exch_tokens.items()
        self.calls.append(("md", exch, len(tokens)))
        fetched = []
        for t in tokens:
            inst = next(i for i in self.master if i["token"] == t)
            if inst["instrumenttype"] == "OPTFUT":
                k = float(inst["strike"]) / (100 if float(inst["strike"]) > 100000 else 1)
                spot = self.spot["fut"]
                ltp = max(spot - k, 0) + 40 if inst["symbol"].endswith("CE") else max(k - spot, 0) + 40
                fetched.append({"symbolToken": t, "ltp": ltp, "opnInterest": 5000, "tradeVolume": 800})
            else:
                fetched.append({"symbolToken": t, "ltp": self.spot["fut"], "opnInterest": 90000, "tradeVolume": 50000})
        return {"data": {"fetched": fetched}}

    def ltpData(self, exch, sym, tok):
        return {"data": {"ltp": self.spot["fut"]}}

    def getCandleData(self, params):
        tok = params["symboltoken"]
        # the nearer contract has 60 daily candles; the later one only 10 (just listed)
        n = 60 if tok == self.near_token else 10
        out = []
        for i in range(n, 0, -1):
            day = TODAY - dt.timedelta(days=i)
            base = 5800 * (1.01 if tok != self.near_token else 1.0)   # later contract trades at a premium
            out.append([f"{day.isoformat()}T09:00:00+05:30", base, base + 30, base - 30, base + i, 1000 + i])
        return {"data": out}


def make_provider(scale):
    master = make_master(scale)
    p = object.__new__(ap.AngelOneDataProvider)
    p.instruments = master
    p._build_indexes()
    p._history_cache, p._history_cache_max_age = {}, 3600
    p._iv_cache, p._universe_cache, p._scale_cache = {}, None, {}
    p.watch_contracts, p._oi_state, p._oi_dirty = set(), None, False
    p._oi_close, p._oi_close_dirty, p._vol_profile, p.oi_stats = None, False, {}, {"prev_close": 0, "session": 0}
    api = FakeApi(master, {"fut": 5830.0})
    api.near_token = p._fut_index["CRUDEOIL"][0]["token"]
    p.smart_api = api
    return p, api


class MCXProviderTests(unittest.TestCase):
    def setUp(self):
        import os, tempfile
        self._cwd = os.getcwd()
        os.chdir(tempfile.mkdtemp())            # the provider writes state/ and cache files into the current folder
        self.addCleanup(os.chdir, self._cwd)
        ap._last_call_at[0] = 0
        ap.MIN_SECONDS_BETWEEN_CALLS = 0
        ap.CANDLE_MIN_GAP = 0
        config.INCLUDE_MINI_CONTRACTS = True
        self.addCleanup(setattr, config, "VOLUME_TIME_ADJUST", config.VOLUME_TIME_ADJUST)
        self.addCleanup(setattr, config, "INCLUDE_MINI_CONTRACTS", config.INCLUDE_MINI_CONTRACTS)
        config.VOLUME_TIME_ADJUST = False      # these tests do not feed 15-minute candles

    def test_only_mcx_rows_are_indexed(self):
        p, _ = make_provider(100)
        self.assertEqual(sorted(p._fut_index), ["CRUDEOIL", "GOLDM"])
        self.assertEqual(sorted(p._opt_index), ["CRUDEOIL"])

    def test_option_expiry_picks_matching_future(self):
        p, _ = make_provider(100)
        expiry, fut = p._underlying_for("CRUDEOIL")
        self.assertEqual(expiry, d(10))
        self.assertEqual(fut["expiry"], d(20))              # first future on/after the option expiry
        self.assertEqual(p._future_for("CRUDEOIL", d(40))["expiry"], d(50))

    def test_strike_scale_detected_both_ways(self):
        for scale in (100, 1):
            p, _ = make_provider(scale)
            self.assertEqual(p._scale("CRUDEOIL", 5830.0), scale)
            expiry, near = p._pick_near_atm("CRUDEOIL", True, 5830.0)
            strikes = sorted({p._strike("CRUDEOIL", i) for i in near})
            self.assertEqual(expiry, d(10))
            self.assertEqual(len(near), 14)                  # 7 CE + 7 PE
            self.assertIn(5850.0, strikes)
            self.assertTrue(all(5650 <= k <= 6000 for k in strikes))

    def test_universe_skips_names_without_options(self):
        p, _ = make_provider(100)
        names = [s for s, _ in p.get_universe()]
        self.assertEqual(names, ["CRUDEOIL"])               # GOLDM has no options in this master; the rest are absent

    def test_history_is_stitched_when_new_contract_is_young(self):
        p, _ = make_provider(100)
        _, fut = p._underlying_for("CRUDEOIL")
        # make the underlying the LATER contract so the nearer one must be stitched in
        later = p._fut_index["CRUDEOIL"][1]
        hist = p._history_for("CRUDEOIL", later)
        self.assertGreaterEqual(len(hist), 55)
        closes = hist["CH_CLOSING_PRICE"].astype(float)
        jump = abs(closes.iloc[-11] / closes.iloc[-10] - 1)  # the join between the contracts
        self.assertLess(jump, 0.02)                          # back-adjusted: no 1% calendar-spread gap left
        self.assertTrue(hist["CH_TIMESTAMP"].is_monotonic_increasing)

    def test_full_snapshot_and_two_stage_scan(self):
        p, api = make_provider(100)
        snaps = p.get_snapshots([("CRUDEOIL", True)])
        self.assertEqual(len(snaps), 1)
        s = snaps[0]
        self.assertEqual(s.symbol, "CRUDEOIL")
        self.assertAlmostEqual(s.spot, 5830.0)
        self.assertEqual(len(s.option_chain), 14)
        self.assertTrue(all(q.lot_size == 100 and q.ltp > 0 and q.oi == 5000 for q in s.option_chain))
        self.assertEqual({q.strike for q in s.option_chain if q.option_type == "CE"}, {5700.0, 5750.0, 5800.0, 5850.0, 5900.0, 5950.0, 6000.0})
        # two-stage: a filter that says "no" gives an empty chain and fewer API calls
        api.calls.clear()
        snaps2 = p.get_snapshots([("CRUDEOIL", True)], chain_filter=lambda snap: False)
        self.assertEqual(snaps2[0].option_chain, [])
        self.assertFalse([c for c in api.calls if c[2] > 1 and c[1] == "MCX" and c[2] >= 14])

    def test_held_contract_far_from_atm_is_still_priced(self):
        p, _ = make_provider(100)
        p.watch_contracts = {("CRUDEOIL", 5500.0, "PE", d(10))}
        snap = p.get_snapshots([("CRUDEOIL", True)])[0]
        self.assertEqual(len(snap.held_quotes), 1)
        self.assertEqual(snap.held_quotes[0].strike, 5500.0)
        self.assertEqual(p.quick_prices(p.watch_contracts)[("CRUDEOIL", 5500.0, "PE", d(10))] > 0, True)

    def test_gold_lot_sizes_are_converted_to_rupees_per_rupee(self):
        """Verified on the live master: GOLD is lotsize 1 (a 1 kg lot) and GOLDM 100 (100 g) while gold premiums are per 10 g."""
        for name, raw, expected in (("GOLD", "1", 100), ("GOLDM", "100", 10), ("CRUDEOIL", "100", 100), ("SILVER", "30", 30),
                                    ("SILVERM", "5", 5), ("NATURALGAS", "1250", 1250), ("CRUDEOILM", "10", 10), ("NATGASMINI", "250", 250)):
            self.assertEqual(ap.AngelOneDataProvider._lot(name, {"lotsize": raw}), expected, name)

    def test_contract_info_and_find_contract(self):
        p, _ = make_provider(100)
        p._scale_cache["CRUDEOIL"] = 100.0
        expiry, lot, strike = p.contract_info("CRUDEOIL", 5800, "CE")
        self.assertEqual((expiry, lot, strike), (d(10), 100, 5800.0))
        self.assertIsNone(p.contract_info("CRUDEOIL", 123456, "CE"))


if __name__ == "__main__":
    unittest.main()
