"""The time stop scales with the time left, extends while the trade is healthy, and early exits are followed afterwards."""
import datetime as dt
import json
import os
import tempfile
import unittest

import config
import learning
import paper_trader as pt
from strategy import TradeIdea


def at(h, m=0):
    return dt.datetime(2026, 12, 2, h, m, 0)


def fake_now(when):
    class D(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return when
        @classmethod
        def today(cls):
            return when
    return type("X", (), {"datetime": D, "date": dt.date, "timedelta": dt.timedelta})


class WindowTests(unittest.TestCase):
    def test_window_scales_with_time_left(self):
        self.assertEqual(config.time_stop_minutes(at(16, 0)), 180)           # 435 min left x 0.45 = 195 -> capped at 3 hours
        self.assertAlmostEqual(config.time_stop_minutes(at(19, 30)), 0.45 * 225, places=3)
        self.assertAlmostEqual(config.time_stop_minutes(at(21, 0)), 60.75, places=2)
        self.assertEqual(config.time_stop_minutes(at(22, 40)), 60)           # never under the floor
        self.assertEqual(config.time_stop_minutes(at(19, 30).isoformat()), config.time_stop_minutes(at(19, 30)))


class ExtendTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._cwd = os.getcwd()
        os.chdir(self.tmp)
        self.addCleanup(os.chdir, self._cwd)
        self.real = pt.dt
        self.addCleanup(setattr, pt, "dt", self.real)
        self.far = (dt.date(2026, 12, 2) + dt.timedelta(days=20)).strftime("%d%b%Y").upper()

    def make(self, opened=(19, 0)):
        a = pt.PaperTradingAccount(log_file=os.path.join(self.tmp, "p.csv"))
        pt.dt = fake_now(at(*opened))
        idea = TradeIdea(symbol="NATGASMINI", option_type="CE", strike=330.0, expiry=self.far, bias="BULLISH", entry=100.0, target1=106.0, target2=110.0,
                         target3=120.0, stoploss=90.0, score=75.0, rationale="t", reasons=["r"], lot_size=250, n_targets=3,
                         context={"is_index": True, "strategy": "intraday_momentum"})
        pos = a.open_trade(idea)
        return a, pos

    def mark(self, a, when, price):
        pt.dt = fake_now(when)
        a.mark_to_market("NATGASMINI", "CE", 330.0, price)

    def test_healthy_flat_trade_is_given_more_time_then_exits_at_the_cap(self):
        a, pos = self.make((19, 0))                                  # window = 0.45 x 255 = 114.75 min
        pos.watch_state, pos.watch_right_side = "FAVORING", True
        self.mark(a, at(20, 55), 101.0)
        self.assertEqual((pos.status, pos.tstop_extra), ("OPEN", 30))
        self.mark(a, at(21, 25), 101.0)                              # 145 min: pushed again
        self.assertEqual(pos.tstop_extra, 60)
        self.mark(a, at(22, 0), 101.0)                               # past 3 hours (180) and the new limit: out
        self.assertEqual((pos.status, pos.fills[-1].level), ("CLOSED", "TSTOP"))
        self.assertTrue(pos.follow)                                  # and it is followed from now on

    def test_weak_or_exit_or_far_from_entry_trades_are_not_extended(self):
        a, pos = self.make((19, 0))
        pos.watch_state, pos.watch_right_side = "WATCH", False
        self.mark(a, at(20, 55), 101.0)
        self.assertEqual(pos.status, "CLOSED")
        a, pos = self.make((19, 0))
        pos.watch_state, pos.watch_right_side = "FAVORING", True
        pos.watch_state = "EXIT"
        self.mark(a, at(20, 55), 101.0)
        self.assertEqual(pos.status, "CLOSED")
        a, pos = self.make((19, 0))
        pos.watch_state, pos.watch_right_side = "", True              # flat band only: 8% down is outside +-5%
        self.mark(a, at(20, 55), 92.0)
        self.assertEqual(pos.status, "CLOSED")

    def test_flat_band_alone_extends_and_the_last_45_minutes_do_not(self):
        a, pos = self.make((19, 0))
        pos.watch_state, pos.watch_right_side = "", True
        self.mark(a, at(20, 55), 102.0)
        self.assertEqual(pos.status, "OPEN")
        a, pos = self.make((21, 0))                                  # window 60 -> due 22:00, only 75 min left -> still extended once ...
        pos.watch_state, pos.watch_right_side = "FAVORING", True
        self.mark(a, at(22, 35), 101.0)                              # ... but at 22:35 only 40 min remain: no extension
        self.assertEqual(pos.status, "CLOSED")

    def test_follow_up_records_targets_reached_after_an_early_exit(self):
        a, pos = self.make((21, 0))
        self.mark(a, at(22, 5), 101.0)
        self.assertEqual(pos.status, "CLOSED")
        pt.dt = fake_now(at(22, 10))
        a.follow_up(pos, 101.0, 102.0, 99.0)                         # baseline
        a.follow_up(pos, 104.0, 108.0, 99.0)                         # a spike to 108: T1 reached
        a.follow_up(pos, 121.0, 122.0, 99.0)                         # then T2 and T3
        self.assertTrue(pos.follow["done"])
        self.assertEqual([e["level"] for e in pos.follow["events"]], ["T1", "T2", "T3"])
        d = os.path.join(self.tmp, "j")
        self.assertEqual(a.save_follow_rows(d), 1)
        self.assertEqual(a.save_follow_rows(d), 0)                   # written once
        rows = learning.follow_rows(d, "2026-12-02")
        self.assertEqual(rows[0]["levels_after"], ["T1", "T2", "T3"])
        self.assertIn("holding would have paid", learning._follow_line(rows[0]))
        rep = learning.daily_report([], "2026-12-02", follow=rows)
        self.assertNotIn("Exited early", rep)                        # (no rows today: the empty-day text)

    def test_follow_up_stop_first_and_report_section(self):
        a, pos = self.make((21, 0))
        self.mark(a, at(22, 5), 101.0)
        pt.dt = fake_now(at(22, 10))
        a.follow_up(pos, 101.0, 102.0, 99.0)
        a.follow_up(pos, 89.0, 102.0, 88.0)
        self.assertEqual([e["level"] for e in pos.follow["events"]], ["SL"])
        d = os.path.join(self.tmp, "j")
        a.save_follow_rows(d)
        row = {"date": "2026-12-02", "symbol": "NATGASMINI", "option_type": "CE", "strike": 330.0, "entry_clock": "21:00", "alerted": True, "outcome": "SQUARE_OFF",
               "exit_level": "TSTOP", "a_pnl": -50.0, "t1_reached": False, "levels_hit": [], "risk_codes": [], "good_codes": []}
        rep = learning.daily_report([row], "2026-12-02", follow=learning.follow_rows(d, "2026-12-02"))
        self.assertIn("Exited early - what happened next", rep)
        self.assertIn("the exit saved money", rep)

    def test_cost_stop_after_target_1_is_followed_with_a_looser_stop(self):
        a, pos = self.make((19, 0))
        self.mark(a, at(19, 10), 107.0)                              # Target 1 books a lot, the stop moves to cost
        self.mark(a, at(19, 20), 99.0)                               # falls back through cost: the rest is stopped
        self.assertEqual(pos.status, "CLOSED")
        self.assertEqual(pos.follow.get("kind"), "cost_stop")
        self.assertEqual(pos.follow["stop"], round(pos.entry * (1 - config.POST_T1_LOOSE_STOP_PCT / 100), 2))
        pt.dt = fake_now(at(19, 30))
        a.follow_up(pos, 99.5, 100.0, 98.0)                          # baseline
        a.follow_up(pos, 112.0, 113.0, 98.0)                         # then T2 (110)
        self.assertEqual([e["level"] for e in pos.follow["events"]], ["T2"])
        a.follow_up(pos, 95.0, 113.0, 94.0)                          # then a drop under the loose stop: finished
        self.assertTrue(pos.follow["done"])
        d = os.path.join(self.tmp, "j")
        a.save_follow_rows(d)
        self.assertIn("a looser stop would have paid", learning._follow_line(learning.follow_rows(d, "2026-12-02")[0]))


if __name__ == "__main__":
    unittest.main()
