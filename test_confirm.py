"""Confirmation score (score v2): five checks of how hard the market is already trending in the trade's direction; shadow by default."""
import unittest

import candidate_report
import config
import confirm
import learning

BULL = {"ema9_15m": 330.31, "ema20_15m": 329.0, "ema_up_15m": True, "vwap": 327.0, "above_vwap": True, "last": 333.0, "day_high": 333.5, "day_low": 320.0}
TREND = {"day_move_pct": 1.8}
BEAR = {"ema9_15m": 7000.0, "ema20_15m": 7020.0, "ema_up_15m": False, "vwap": 7040.0, "above_vwap": False, "last": 6980.0, "day_high": 7100.0, "day_low": 6975.0}


class EvaluateTests(unittest.TestCase):
    def test_all_five_for_a_hard_trending_call(self):
        ev = confirm.evaluate(True, BULL, TREND)
        self.assertTrue(ev["known"])
        self.assertEqual(ev["count"], 5)
        self.assertAlmostEqual(ev["bonus"], 1.6 * 3, places=2)

    def test_a_put_is_read_the_other_way_round(self):
        ev = confirm.evaluate(False, BEAR, {"day_move_pct": -1.6})
        self.assertEqual(ev["count"], 5)
        self.assertEqual(confirm.evaluate(True, BEAR, {"day_move_pct": -1.6})["count"], 0)       # the same picture is wrong for a call

    def test_weak_picture_costs_points_and_the_bonus_is_clamped(self):
        weak = dict(BULL, ema_up_15m=False, ema9_15m=329.0, ema20_15m=330.0, last=327.1, day_low=320.0, day_high=340.0)
        ev = confirm.evaluate(True, weak, {"day_move_pct": 0.1})
        self.assertEqual(ev["count"], 0)
        self.assertAlmostEqual(ev["bonus"], -3.2, places=2)
        old = config.CONFIRM_POINTS_EACH
        config.CONFIRM_POINTS_EACH = 5.0                                                          # a steeper setting hits the clamps
        self.addCleanup(setattr, config, "CONFIRM_POINTS_EACH", old)
        self.assertEqual(confirm.evaluate(True, weak, {"day_move_pct": 0.1})["bonus"], config.CONFIRM_MIN_BONUS)
        self.assertEqual(confirm.evaluate(True, BULL, TREND)["bonus"], config.CONFIRM_MAX_BONUS)

    def test_missing_picture_gives_no_bonus(self):
        self.assertEqual(confirm.evaluate(True, None, TREND), {"known": False, "flags": {}, "count": 0, "bonus": 0.0})
        self.assertEqual(confirm.evaluate(True, {"ema_up_15m": None}, TREND)["bonus"], 0.0)

    def test_it_is_shadow_by_default(self):
        self.assertFalse(config.SCORE_CONFIRM_LIVE)
        self.assertTrue(config.SCORE_CONFIRM_RECORD)


def row(**k):
    r = {"date": "2026-12-15", "symbol": "CRUDEOILM", "strike": 7050.0, "option_type": "CE", "entry_clock": "15:50", "alerted": False, "strategy": "daily_trend",
         "variant": None, "score": 66.0, "t1_reached": True, "a_pnl": 98.0, "intraday": BULL, "trend_daily": TREND, "score_parts": {}}
    r.update(k)
    return r


class StoredRowTests(unittest.TestCase):
    def test_row_v2(self):
        self.assertEqual(confirm.row_v2(row()), (round(66.0 + 4.8, 1), 5))
        self.assertIsNone(confirm.row_v2(row(strategy="intraday")))
        self.assertIsNone(confirm.row_v2(row(variant="index_regime")))
        self.assertIsNone(confirm.row_v2(row(intraday=None)))

    def test_silent_reason_names_the_bonus(self):
        self.assertIn("confirmation bonus", learning.silent_reason(row()))
        self.assertNotIn("confirmation bonus", learning.silent_reason(row(score=60.0)))          # 60 + 4.8 is still under 70

    def test_report_lines(self):
        rows = [row(), row(strike=7100.0, score=71.0, entry_clock="16:00", alerted=True, a_pnl=50.0),
                row(strike=7200.0, score=72.0, entry_clock="17:00", t1_reached=False, a_pnl=-300.0, intraday=dict(BULL, ema_up_15m=False, ema9_15m=329.0, last=326.0),
                    trend_daily={"day_move_pct": 0.0})]
        text = "\n".join(candidate_report.v2_lines(rows))
        self.assertIn("newly alerted by v2: 1 trade", text)
        self.assertIn("dropped by v2: 1 trade", text)
        day = "\n".join(candidate_report.day_lines(rows, "2026-12-15", []))
        self.assertIn("Score v2", day)
        self.assertIn("shadow - not applied", day)


if __name__ == "__main__":
    unittest.main()
