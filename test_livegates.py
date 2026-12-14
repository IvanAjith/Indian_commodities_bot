"""The LIVE gates stop an alert (not the trade's tracking): each has a switch, blocked calls are tagged for the weekly review."""
import json
import os
import tempfile
import unittest

import candidate_report
import config
import journal
import livegates
import paper_trader as pt
from strategy import TradeIdea
from test_timestop import at, fake_now
import datetime as dt


class GateTests(unittest.TestCase):
    def setUp(self):
        self.saved = {k: getattr(config, k) for k in dir(config) if k.startswith("LIVE_")}
        self.addCleanup(lambda: [setattr(config, k, v) for k, v in self.saved.items()])

    def b(self, clock="17:00", symbol="CRUDEOILM", strategy="intraday", room=1.0):
        return livegates.blocks({"score_parts": {"room_pct": room}}, symbol, strategy, clock)

    def test_clean_signal_alerts(self):
        self.assertEqual(self.b(), [])

    def test_time_gate(self):
        self.assertEqual(self.b("19:00"), ["time_gate"])
        self.assertEqual(self.b("18:59"), [])
        self.assertEqual(self.b("21:10", strategy="daily_trend"), ["time_gate"])      # applies to daily-trend alerts too

    def test_room_gate(self):
        self.assertEqual(self.b(room=0.39), ["room_gate"])
        self.assertEqual(self.b(room=0.4), [])
        self.assertEqual(livegates.blocks({"score_parts": {}}, "CRUDEOILM", "intraday", "17:00"), [])      # room unknown: alert

    def test_natgas_intraday_only(self):
        self.assertEqual(self.b(symbol="NATGASMINI"), ["natgas_intraday"])
        self.assertEqual(self.b(symbol="NATGASMINI", strategy="daily_trend"), [])

    def test_fullsize_twin(self):
        self.assertEqual(self.b(symbol="CRUDEOIL", strategy="daily_trend"), ["fullsize_twin"])
        self.assertEqual(self.b(symbol="NATURALGAS", strategy="daily_trend"), ["fullsize_twin"])

    def test_gates_stack_and_each_has_a_switch(self):
        self.assertEqual(self.b("20:30", "NATGASMINI", room=0.1), ["time_gate", "room_gate", "natgas_intraday"])
        config.LIVE_GATE_TIME = config.LIVE_GATE_ROOM = config.LIVE_GATE_NO_INTRADAY_NATGAS = config.LIVE_GATE_FULLSIZE_SILENT = False
        self.assertEqual(self.b("20:30", "NATGASMINI", room=0.1), [])
        self.assertEqual(self.b(symbol="CRUDEOIL", strategy="daily_trend"), [])

    def test_bad_input_never_blocks_by_accident(self):
        self.assertEqual(livegates.blocks(None, "CRUDEOILM", "intraday", "not-a-time"), [])


class TagTests(unittest.TestCase):
    def test_blocked_call_is_journaled_with_its_tag_and_reported(self):
        tmp = tempfile.mkdtemp()
        far = (dt.date(2026, 12, 2) + dt.timedelta(days=20)).strftime("%d%b%Y").upper()
        real = pt.dt
        self.addCleanup(setattr, pt, "dt", real)
        a = pt.PaperTradingAccount(log_file=os.path.join(tmp, "p.csv"))
        pt.dt = fake_now(at(20, 10))
        idea = TradeIdea(symbol="NATGASMINI", option_type="CE", strike=330.0, expiry=far, bias="BULLISH", entry=100.0, target1=106.0, target2=110.0,
                         target3=120.0, stoploss=90.0, score=75.0, rationale="t", reasons=["r"], lot_size=250, n_targets=3,
                         context={"is_index": True, "strategy": "intraday_momentum", "entry_clock": "20:10", "live_block": ["time_gate", "natgas_intraday"]})
        pos = a.open_trade(idea, shadow=True)
        old = config.JOURNAL_DIR
        config.JOURNAL_DIR = tmp
        self.addCleanup(setattr, config, "JOURNAL_DIR", old)
        pt.dt = fake_now(at(20, 40))
        a.exit_position(pos, 90.0, "SL")
        row = [json.loads(x) for x in open(os.path.join(tmp, "trades.jsonl"))][0]
        self.assertFalse(row["alerted"])
        self.assertEqual(row["live_block"], ["time_gate", "natgas_intraday"])
        text = "\n".join(candidate_report.day_lines([dict(row, date="2026-12-14")], "2026-12-14", []))
        self.assertIn("Live gates", text)
        self.assertIn("saved", text)                                    # the blocked call lost money, so the gate saved it
        self.assertIn("stopped and tracked silently", "\n".join(candidate_report.live_gate_lines([row])))
        self.assertIn("19:00", "\n".join(candidate_report.live_gate_lines([row])))


class IsolationTests(unittest.TestCase):
    def test_only_main_uses_the_gates_and_nothing_live_uses_the_background_rules(self):
        for name in ("intraday.py", "strategy.py", "screener.py", "gates.py", "triggers.py", "tradewatch.py", "main.py"):
            with open(name, encoding="utf-8") as fh:
                text = fh.read()
            self.assertNotIn("import candidate", text, name)
            self.assertNotIn("candidate_report", text, name)
        with open("main.py", encoding="utf-8") as fh:
            self.assertIn("import livegates", fh.read())


if __name__ == "__main__":
    unittest.main()
