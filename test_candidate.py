"""Candidate rules are background only: they tag rows and measure held-on outcomes, and never touch the live alert or exit path."""
import datetime as dt
import json
import os
import tempfile
import unittest

import candidate
import candidate_report
import config
import journal
import paper_trader as pt
from strategy import TradeIdea
from test_timestop import at, fake_now


def row(**kw):
    r = {"entry_clock": "17:00", "strategy": "intraday", "variant": None, "symbol": "CRUDEOILM", "score_parts": {"room_pct": 1.0}, "risk_codes": [],
         "volume_ratio": 1.0, "alerted": True, "a_pnl": 100.0, "t1_reached": True, "date": "2026-12-14"}
    r.update(kw)
    return r


class RuleTests(unittest.TestCase):
    def test_clean_row_passes(self):
        self.assertEqual(candidate.blocked_by(row()), [])

    def test_each_rule(self):
        self.assertEqual(candidate.blocked_by(row(entry_clock="19:00")), ["time_gate"])
        self.assertEqual(candidate.blocked_by(row(entry_clock="18:59")), [])
        self.assertEqual(candidate.blocked_by(row(score_parts={"room_pct": 0.39})), ["room_gate"])
        self.assertEqual(candidate.blocked_by(row(score_parts={"room_pct": 0.4})), [])
        self.assertEqual(candidate.blocked_by(row(score_parts={})), [])                       # room unknown: not blocked
        self.assertEqual(candidate.blocked_by(row(risk_codes=["intraday_against"])), ["trend_against"])
        self.assertEqual(candidate.blocked_by(row(symbol="NATGASMINI")), ["natgas_intraday"])
        self.assertEqual(candidate.blocked_by(row(strategy="daily_trend", symbol="NATGASMINI", volume_ratio=1.5)), [])          # Natgas daily-trend stays
        self.assertEqual(candidate.blocked_by(row(strategy="daily_trend", volume_ratio=1.1)), ["volume_floor"])
        self.assertEqual(candidate.blocked_by(row(strategy="daily_trend", volume_ratio=1.2)), [])
        self.assertEqual(candidate.blocked_by(row(strategy="daily_trend", variant="index_regime", volume_ratio=0.5)), [])   # regime tests: no volume rule

    def test_several_rules_stack(self):
        self.assertEqual(candidate.blocked_by(row(entry_clock="20:30", symbol="NATGASMINI", score_parts={"room_pct": 0.1})),
                         ["time_gate", "room_gate", "natgas_intraday"])

    def test_momexit_defer(self):
        self.assertTrue(candidate.momexit_defer(-2.4, 15.6))
        self.assertFalse(candidate.momexit_defer(-2.4, 45))                 # open long enough: the exit stands
        self.assertFalse(candidate.momexit_defer(-8.5, 20))                 # down 7%+: the exit stands
        self.assertFalse(candidate.momexit_defer(None, 20))


class JournalTagTests(unittest.TestCase):
    def test_trade_row_carries_the_tag_and_the_exit_rule(self):
        tmp = tempfile.mkdtemp()
        far = (dt.date(2026, 12, 2) + dt.timedelta(days=20)).strftime("%d%b%Y").upper()
        real = pt.dt
        self.addCleanup(setattr, pt, "dt", real)
        a = pt.PaperTradingAccount(log_file=os.path.join(tmp, "p.csv"))
        pt.dt = fake_now(at(20, 30))
        idea = TradeIdea(symbol="NATGASMINI", option_type="CE", strike=330.0, expiry=far, bias="BULLISH", entry=100.0, target1=106.0, target2=110.0,
                         target3=120.0, stoploss=90.0, score=75.0, rationale="t", reasons=["r"], lot_size=250, n_targets=3,
                         context={"is_index": True, "strategy": "intraday_momentum", "entry_clock": "20:30"})
        pos = a.open_trade(idea)
        pos.watch_rule, pos.watch_note = "E3", "no follow-through"
        old = config.JOURNAL_DIR
        config.JOURNAL_DIR = tmp
        self.addCleanup(setattr, config, "JOURNAL_DIR", old)
        pt.dt = fake_now(at(20, 50))
        a.exit_position(pos, 97.0, "MOMEXIT")
        rows = [json.loads(x) for x in open(os.path.join(tmp, "trades.jsonl"))]
        self.assertEqual(rows[0]["candidate"]["blocked_by"], ["time_gate", "natgas_intraday"])
        self.assertEqual(rows[0]["exit_rule"], "E3")
        self.assertTrue(-6.0 < rows[0]["exit_loss_pct"] < -3.0)             # about -3% plus the exit slippage
        # the follow-up now records what holding on would have paid
        self.assertEqual(pos.follow["rule"], "E3")
        pt.dt = fake_now(at(21, 10))
        a.follow_up(pos, 107.0)                                           # T1 reached after the exit
        pt.dt = fake_now(at(21, 20))
        a.follow_up(pos, 99.0)                                            # then back under cost: the stop (moved to cost after T1) ends it
        self.assertTrue(pos.follow["done"])
        a.save_follow_rows(tmp, finish=True)
        d = [json.loads(x) for x in open(os.path.join(tmp, "follow.jsonl"))][0]
        # 3 lots of 250: one sold at 106 (+6 x 250), two stopped at cost (0); the real exit was 3 lots at about 97 (loss)
        self.assertAlmostEqual(d["held_pnl"], (106.0 - pos.entry) * 250, delta=1)
        self.assertGreater(d["held_vs_actual"], 0)
        self.assertTrue(d["candidate_defer"] is False or d["candidate_defer"] is True)
        self.assertEqual(d["exit_rule"], "E3")


class ReportTests(unittest.TestCase):
    def test_day_lines_and_full_report(self):
        rows = [row(a_pnl=-500, t1_reached=False, entry_clock="20:10", date="2026-12-14"), row(a_pnl=300, date="2026-12-14")]
        follow = [{"date": "2026-12-14", "exit_level": "MOMEXIT", "held_pnl": 200.0, "actual_pnl": -300.0, "held_vs_actual": 500.0, "candidate_defer": True,
                   "levels_after": ["T1"], "exit_rule": "E1"}]
        text = "\n".join(candidate_report.day_lines(rows, "2026-12-14", follow))
        self.assertIn("nothing changed live", text)
        self.assertIn("kept 1", text)
        self.assertIn("+₹500", text)
        full = "\n".join(candidate_report.full_lines(rows, follow))
        self.assertIn("AFTER 2026-12-11", full)
        self.assertIn("E1", full)

    def test_nothing_to_say_is_silent(self):
        self.assertEqual(candidate_report.day_lines([], "2026-12-14", []), [])

    def test_live_path_does_not_use_candidate(self):
        for name in ("main.py", "intraday.py", "strategy.py", "screener.py", "gates.py", "triggers.py", "tradewatch.py"):
            with open(name, encoding="utf-8") as fh:
                text = fh.read()
                self.assertNotIn("import candidate", text, name)
                self.assertNotIn("candidate_report", text, name)


if __name__ == "__main__":
    unittest.main()
