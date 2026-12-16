import unittest
import learning


def row(**k):
    r = {"date": "2026-12-01", "symbol": "CRUDEOILM", "strike": 7950.0, "option_type": "CE", "entry_clock": "19:42", "alerted": True, "strategy": "intraday",
         "score": 74, "t1_reached": True, "levels_hit": ["T1"], "outcome": "COST_STOP", "a_pnl": 100.0, "peak_gain_pct": 10, "risk_codes": [], "good_codes": []}
    r.update(k)
    return r


class LearningTests(unittest.TestCase):
    def test_report_has_every_section(self):
        rows = [row(), row(alerted=False, variant="index_regime", entry_clock="15:48", strike=7900.0, outcome="ALL_TARGETS", levels_hit=["T1", "T2", "T3"]),
                row(alerted=False, variant="index_regime", entry_clock="17:00", strike=7950.0),
                row(alerted=False, variant="index_regime", entry_clock="17:10", strike=8000.0),
                row(outcome="STOP_BEFORE_T1", t1_reached=False, levels_hit=[], a_pnl=-300.0, risk_codes=["stretched"])]
        t = learning.daily_report(rows, "2026-12-01")
        for h in ("Silent calls that reached targets", "Why the alerted calls did what they did", "What we learn", "Recommended tuning"):
            self.assertIn(h, t)
        self.assertIn("stoploss was hit first", t)
        self.assertTrue(any(c == "REGIME_TO_ALERT" for c, _, _ in learning.recommendations(rows)))

    def test_combined_report_is_one_message_with_summary_first(self):
        t = learning.combined_report([row()], "2026-12-01", "SUMMARY-TEXT", "NIGHTLY-NOTE")
        self.assertTrue(t.index("Day report") < t.index("SUMMARY-TEXT") < t.index("What today taught us") < t.index("NIGHTLY-NOTE"))
        self.assertNotIn("NIGHTLY", learning.combined_report([row()], "2026-12-01", "S"))

    def test_each_strike_counts_once_and_full_size_twins_are_left_out(self):
        rows = [row(alerted=False, variant="index_regime", entry_clock="21:35", strike=7000.0, a_pnl=400.0),
                row(alerted=False, entry_clock="21:36", strike=7000.0, score=67, a_pnl=400.0),                 # same signal again: merged
                row(alerted=False, symbol="CRUDEOIL", entry_clock="21:35", strike=7000.0, a_pnl=6000.0)]        # full-size twin: left out
        silent, twins, dups = learning.tidy_silent(rows)
        self.assertEqual((len(silent), twins, dups), (1, 1, 1))
        self.assertIsNone(silent[0].get("variant"))                                                             # the real score test is kept
        t = learning.daily_report(rows, "2026-12-01")
        self.assertIn("Silent calls: 1 -", t)
        self.assertNotIn("6,000", t)
        self.assertIn("full-size twin", t)

    def test_separate_trades_on_one_strike_are_not_merged_and_unpaired_full_size_is_scaled(self):
        rows = [row(alerted=False, variant="index_regime", entry_clock="15:35", strike=365.0, a_pnl=500.0),
                row(alerted=False, entry_clock="18:47", strike=365.0, a_pnl=450.0),
                row(alerted=False, variant="index_regime", entry_clock="19:52", strike=365.0, a_pnl=-900.0, t1_reached=False),       # a loser on the same strike stays visible
                row(alerted=False, symbol="CRUDEOIL", entry_clock="21:40", strike=7150.0, a_pnl=4000.0)]                                # no mini twin: kept, at mini size
        silent, twins, dups = learning.tidy_silent(rows)
        self.assertEqual((len(silent), twins, dups), (4, 0, 0))
        self.assertAlmostEqual(sum(r["a_pnl"] for r in silent), 500 + 450 - 900 + 400, places=1)
        self.assertTrue(any(r.get("scaled_from_full_size") for r in silent))

    def test_tuning_ideas_ignore_calls_the_live_gates_stop_and_unprofitable_ideas(self):
        # three near-miss silent calls that all reached T1 - but they entered after 19:00, which the live gate stops on purpose
        late = [row(alerted=False, score=67, strike=7000.0 + i, entry_clock="21:35") for i in range(3)]
        self.assertFalse(any(c == "LOWER_ALERT_SCORE" for c, _, _ in learning.recommendations(late)))
        early = [row(alerted=False, score=67, strike=7000.0 + i, entry_clock="16:35") for i in range(3)]
        self.assertTrue(any(c == "LOWER_ALERT_SCORE" for c, _, _ in learning.recommendations(early)))
        losing = [row(alerted=False, score=67, strike=7000.0 + i, entry_clock="16:35", a_pnl=-50.0) for i in range(3)]
        self.assertFalse(any(c == "LOWER_ALERT_SCORE" for c, _, _ in learning.recommendations(losing)))   # reached T1 but lost money overall
        reg = [row(alerted=False, variant="index_regime", strike=7000.0 + i, entry_clock="16:35", a_pnl=-100.0) for i in range(4)]
        self.assertFalse(any(c == "REGIME_TO_ALERT" for c, _, _ in learning.recommendations(reg)))        # a losing regime test is never promoted

    def test_a_day_without_alerts_says_why_and_counts_winners_after_the_cut_off(self):
        rows = [row(alerted=False, score=67, strike=7000.0, entry_clock="21:35", a_pnl=376.0),
                row(alerted=False, score=66, strike=7050.0, entry_clock="15:50", a_pnl=98.0)]
        t = learning.daily_report(rows, "2026-12-01")
        self.assertIn("no alert was sent today", t)
        self.assertNotIn("the alerts missed", t)
        self.assertIn("entered after the 19:00 cut-off", t)

    def test_empty_day(self):
        self.assertIn("nothing to learn", learning.daily_report([], "2026-12-01"))


if __name__ == "__main__":
    unittest.main()
