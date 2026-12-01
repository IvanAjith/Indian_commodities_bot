"""
Offline checks of the spike check: a target or stop is a RESTING ORDER, so a price that touched it between two polls must count. Run:  python -m unittest test_spike -v
Modelled on the live case of 1 Dec 2026: CRUDEOILM 7950 CE, entry 320.02, T1 335.86, T2 349.17, T3 368.81, stop 285.17; the chart wick went above 368.81 while the
bot's polls never saw more than 367.00.
"""
import datetime as dt
import os
import tempfile
import unittest

import config
from paper_trader import PaperTradingAccount
from strategy import TradeIdea


class SpikeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._cwd = os.getcwd()
        os.chdir(self.tmp)
        self.addCleanup(os.chdir, self._cwd)
        self.fills, self.t1s = [], []
        self.acct = PaperTradingAccount(log_file=os.path.join(self.tmp, "p.csv"), on_fill=lambda p, lv, lots, pr: self.fills.append((lv, lots, pr)),
                                        on_t1=lambda p, pr: self.t1s.append(pr))
        far = (dt.date.today() + dt.timedelta(days=20)).strftime("%d%b%Y").upper()
        idea = TradeIdea(symbol="CRUDEOILM", option_type="CE", strike=7950.0, expiry=far, bias="BULLISH", entry=316.85, target1=335.86, target2=349.17,
                         target3=368.81, stoploss=285.17, score=74.0, rationale="t", reasons=["r"], lot_size=10, n_targets=3, context={"is_index": True})
        self.pos = self.acct.open_trade(idea)            # paper entry 320.02 after 1% slippage

    def test_the_first_sighting_only_records_a_baseline(self):
        self.acct.observe_range(self.pos, 400.0, 250.0)                      # a day high far above every target, seen for the first time
        self.assertEqual((self.pos.status, self.pos.seen_high, self.pos.seen_low), ("OPEN", 400.0, 250.0))
        self.acct.observe_range(self.pos, 400.0, 250.0)                      # unchanged: still nothing
        self.assertEqual(self.pos.fills, [])

    def test_a_wick_above_target_3_books_all_three_targets_at_their_prices(self):
        self.acct.observe_range(self.pos, 367.0, 294.0)                      # baseline: the polls had seen 367.00
        self.acct.observe_range(self.pos, 370.7, 294.0)                      # a new high of 370.70 printed in between: above Target 3
        self.assertEqual(self.pos.status, "CLOSED")
        self.assertEqual([f.level for f in self.pos.fills], ["T1", "T2", "T3"])
        self.assertEqual([f.price for f in self.pos.fills], [335.86, 349.17, 368.81])      # resting limit orders: filled AT the targets, no slippage
        self.assertEqual([f[0] for f in self.fills], ["T1", "T2", "T3"])                   # the messages go out too
        self.assertEqual(self.t1s, [335.86])
        want = ((335.86 - 320.02) + (349.17 - 320.02) + (368.81 - 320.02)) * 10
        self.assertAlmostEqual(self.pos.actual_pnl(), round(want, 2), places=2)

    def test_a_smaller_spike_books_only_what_it_reached_and_moves_the_stop(self):
        self.acct.observe_range(self.pos, 330.0, 300.0)
        self.acct.observe_range(self.pos, 340.0, 300.0)                      # new high 340: Target 1 (335.86) only
        self.assertEqual((self.pos.status, sorted(self.pos.booked_levels)), ("PARTIAL", ["T1"]))
        self.assertEqual(self.pos.stoploss, self.pos.entry)                  # the stop moved to cost after Target 1
        self.acct.observe_range(self.pos, 352.0, 300.0)                      # then 352: Target 2 (349.17); the stop trails up to Target 1
        self.assertEqual(sorted(self.pos.booked_levels), ["T1", "T2"])
        self.assertEqual(self.pos.stoploss, self.pos.target1)

    def test_a_new_low_through_the_stop_is_a_stop_and_beats_a_target_in_the_same_range(self):
        self.acct.observe_range(self.pos, 330.0, 300.0)
        self.acct.observe_range(self.pos, 340.0, 280.0)                      # a range holding both the stop (285.17) and Target 1: the cautious order wins
        self.assertEqual((self.pos.status, self.pos.fills[-1].level), ("CLOSED", "SL"))
        self.assertEqual(self.pos.booked_levels, set())
        self.assertAlmostEqual(self.pos.fills[-1].price, round(285.17 * 0.99, 2), places=2)    # a stop is a market order: slippage applies

    def test_a_high_that_does_not_exceed_the_last_seen_one_changes_nothing(self):
        self.acct.observe_range(self.pos, 350.0, 300.0)
        self.acct.observe_range(self.pos, 349.0, 301.0)
        self.acct.observe_range(self.pos, 350.0, 300.0)
        self.assertEqual((self.pos.status, self.pos.fills), ("OPEN", []))

    def test_the_peak_and_trough_follow_the_range_and_silent_trades_work_the_same(self):
        self.acct.observe_range(self.pos, 330.0, 300.0)
        self.acct.observe_range(self.pos, 345.0, 290.0)
        self.assertEqual((self.pos.peak_price, self.pos.trough_price), (345.0, 290.0))
        silent = self.acct.open_trade(TradeIdea(symbol="NATGASMINI", option_type="CE", strike=320.0, expiry=self.pos.expiry, bias="BULLISH", entry=21.87,
                                                target1=24.9, target2=28.14, target3=32.47, stoploss=17.75, score=60.0, rationale="t", reasons=["r"],
                                                lot_size=250, n_targets=3, context={"is_index": True}), shadow=True)
        before = len(self.fills)
        self.acct.observe_range(silent, 25.0, 21.0)
        self.acct.observe_range(silent, 33.0, 21.0)
        self.assertEqual(silent.status, "CLOSED")
        self.assertEqual([f.level for f in silent.fills], ["T1", "T2", "T3"])
        self.assertEqual(len(self.fills), before)                             # silent trades never send messages

    def test_state_keeps_the_baseline_across_a_handover(self):
        self.acct.observe_range(self.pos, 360.0, 300.0)
        path = os.path.join(self.tmp, "state.json")
        self.acct.save_state(path)
        b = PaperTradingAccount(log_file=os.path.join(self.tmp, "q.csv"))
        b.load_state(path)
        r = b.open_positions[0]
        self.assertEqual((r.seen_high, r.seen_low), (360.0, 300.0))
        b.observe_range(r, 360.0, 300.0)                                      # nothing new after the hand-over: nothing booked
        self.assertEqual(r.fills, [])


class QuoteTests(unittest.TestCase):
    def test_quotes_carry_the_day_high_and_low(self):
        from test_mcx_provider import make_provider
        p, api = make_provider(100)
        orig = api.getMarketData

        def with_hl(mode, exch_tokens):
            out = orig(mode, exch_tokens)
            for row in out["data"]["fetched"]:
                row["high"], row["low"] = row["ltp"] + 7.5, row["ltp"] - 3.25
            return out
        api.getMarketData = with_hl
        snap = p.get_snapshots([("CRUDEOIL", True)])[0]
        q = snap.option_chain[0]
        self.assertAlmostEqual(q.day_high - q.ltp, 7.5)
        self.assertAlmostEqual(q.ltp - q.day_low, 3.25)
        keys = {("CRUDEOIL", snap.option_chain[0].strike, snap.option_chain[0].option_type, snap.option_chain[0].expiry)}
        prices = p.quick_prices(keys)
        (k, ltp), = prices.items()
        self.assertEqual(p.last_ranges[k], (ltp + 7.5, ltp - 3.25))


if __name__ == "__main__":
    unittest.main()


class CorrectionTests(unittest.TestCase):
    def test_correction_shows_all_targets_once_and_adjusts_capital(self):
        import datetime as dt
        import paper_trader as pt
        c = dict(config.PAPER_CORRECTIONS[0])
        day = c["opened_at"][:10]
        real = pt.dt
        class D(dt.date):
            @classmethod
            def today(cls):
                return dt.date.fromisoformat(day)
        pt.dt = type("X", (), {"date": D, "datetime": dt.datetime, "timedelta": dt.timedelta})
        try:
            a = pt.PaperTradingAccount()
            base = a.capital
            self.assertEqual(a.apply_corrections(), 1)
            self.assertEqual(a.apply_corrections(), 0)                       # only once
            pos = a.open_positions[0]
            self.assertEqual((pos.status, pos.booked_levels), ("CLOSED", {"T1", "T2", "T3"}))
            self.assertAlmostEqual(a.capital - base, sum(f.pnl for f in pos.fills) - c["was_pnl"], places=2)
        finally:
            pt.dt = real
