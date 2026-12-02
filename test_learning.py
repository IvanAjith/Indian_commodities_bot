import unittest
import learning


def row(**k):
    r = {"date": "2026-12-01", "symbol": "CRUDEOILM", "strike": 7950.0, "option_type": "CE", "entry_clock": "19:42", "alerted": True, "strategy": "intraday",
         "score": 74, "t1_reached": True, "levels_hit": ["T1"], "outcome": "COST_STOP", "a_pnl": 100.0, "peak_gain_pct": 10, "risk_codes": [], "good_codes": []}
    r.update(k)
    return r


class LearningTests(unittest.TestCase):
    def test_report_has_every_section(self):
        rows = [row(), row(alerted=False, variant="index_regime", entry_clock="15:48", outcome="ALL_TARGETS", levels_hit=["T1", "T2", "T3"]),
                row(alerted=False, variant="index_regime", entry_clock="17:00"),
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

    def test_empty_day(self):
        self.assertIn("nothing to learn", learning.daily_report([], "2026-12-01"))


if __name__ == "__main__":
    unittest.main()
