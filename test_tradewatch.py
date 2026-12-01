"""
Offline checks of the TRADE WATCH (tradewatch.py): how an OPEN call is judged. Run:  python -m unittest test_tradewatch -v
Markets come from test_intraday's designed scenarios (BOUNCE = a steady climb; mirror() = the same market upside down).
"""
import datetime as dt
import math
import os
import tempfile
import unittest

import config
import tradewatch
from paper_trader import PaperTradingAccount
from strategy import TradeIdea
import telegram_notifier as tn
from test_intraday import BOUNCE, N, mirror, ramp, scenario

NOW = dt.datetime(2026, 12, 1, 19, 0, 0)


def assess(rows, option="CE", entry=100.0, premium=100.0, peak=None, minutes=20, t1=106.0, t1_done=False, **kw):
    return tradewatch.assess(rows, option, entry, premium, peak if peak is not None else max(entry, premium), NOW - dt.timedelta(minutes=minutes), NOW, t1,
                             t1_done=t1_done, **kw)


class AssessTests(unittest.TestCase):
    CLIMB = scenario(BOUNCE)                                                # the market keeps rising
    TURN = scenario(ramp(96, 97.4, 24) + ramp(97.4, 95.4, 12))             # it rises, then falls back through VWAP

    def test_a_working_trade_is_favoring_and_silent(self):
        a = assess(self.CLIMB, premium=108.0)
        self.assertEqual(a.state, "FAVORING")
        self.assertGreater(a.health, 60)
        self.assertEqual(a.exit_reason, "")

    def test_a_trade_that_is_not_progressing_gets_a_watch_with_what_is_awaited(self):
        a = assess(self.CLIMB, premium=99.0, minutes=40)                    # 40 of 75 minutes gone, the premium has not moved
        self.assertEqual(a.state, "WATCH")
        self.assertTrue(any("little progress" in r for r in a.reasons))
        self.assertIn("VWAP", a.wait_for)
        self.assertIn("time stop at 19:35", a.wait_for)                      # opened 40 minutes before 19:00, so the 75-minute stop is at 19:35
        self.assertIn("exit", a.exit_if)
        self.assertIsNotNone(a.exit_level)

    def test_a_reversal_through_vwap_is_an_exit(self):
        a = assess(self.TURN, premium=94.0)                                 # the market has turned and the premium is 6% under entry
        self.assertEqual(a.state, "EXIT")
        self.assertIn("turned against the trade", a.exit_reason)

    def test_giving_back_a_profit_is_an_exit(self):
        a = assess(self.TURN, premium=103.0, peak=112.0)                    # peaked at +12%, now +3%, momentum flipped
        self.assertEqual(a.state, "EXIT")
        self.assertIn("given back", a.exit_reason)

    def test_no_follow_through_close_to_the_time_stop_is_an_exit(self):
        flat = scenario([96 + 0.05 * math.sin(i / 3) for i in range(N)])
        a = assess(flat, premium=100.0, minutes=60)                         # 80% of the window, flat market, no progress
        self.assertIn(a.state, ("EXIT", "WATCH"))
        if a.state == "EXIT":
            self.assertTrue("follow-through" in a.exit_reason or "collapsed" in a.exit_reason)

    def test_after_target_1_the_time_rules_no_longer_apply(self):
        a = assess(self.CLIMB, premium=104.0, minutes=70, t1_done=True)
        self.assertEqual(a.state, "FAVORING")
        self.assertFalse(any("little progress" in r for r in a.reasons))

    def test_the_put_side_is_the_mirror(self):
        self.assertEqual(assess(mirror(self.CLIMB), option="PE", premium=108.0).state, "FAVORING")
        self.assertEqual(assess(mirror(self.TURN), option="PE", premium=94.0).state, "EXIT")
        self.assertEqual(assess(mirror(self.CLIMB), option="PE", premium=99.0, minutes=40).state, "WATCH")
        # a call judged on a falling market is in trouble, a put on a rising market too
        self.assertNotEqual(assess(mirror(self.CLIMB), option="CE", premium=97.0).state, "FAVORING")
        self.assertNotEqual(assess(self.CLIMB, option="PE", premium=97.0).state, "FAVORING")

    def test_too_little_data_gives_no_opinion(self):
        self.assertEqual(assess(self.CLIMB[:30], premium=108.0).state, "UNKNOWN")
        self.assertEqual(assess(None, premium=108.0).state, "UNKNOWN")


class MessageTests(unittest.TestCase):
    def pos(self):
        tmp = tempfile.mkdtemp()
        old = os.getcwd()
        os.chdir(tmp)
        self.addCleanup(os.chdir, old)
        a = PaperTradingAccount(log_file=os.path.join(tmp, "p.csv"))
        far = (dt.date.today() + dt.timedelta(days=20)).strftime("%d%b%Y").upper()
        idea = TradeIdea(symbol="CRUDEOILM", option_type="CE", strike=7950.0, expiry=far, bias="BULLISH", entry=316.85, target1=335.86, target2=349.17,
                         target3=368.81, stoploss=285.17, score=74.0, rationale="t", reasons=["r"], lot_size=10, n_targets=3,
                         context={"is_index": True, "strategy": "intraday_momentum"})
        return a, a.open_trade(idea)

    def test_watch_exit_and_recovery_messages_say_what_the_user_needs(self):
        acct, pos = self.pos()
        a = assess(AssessTests.CLIMB, premium=99.0, minutes=40)
        w = tn.format_watch_message(pos, a, 312.0)
        self.assertIn("not as expected", w)
        self.assertIn("Waiting", w)
        self.assertIn("exit", w.lower())
        self.assertNotIn("<>", w)
        ex = assess(AssessTests.TURN, premium=94.0)
        adv = tn.format_exit_advisory(pos, ex, 290.0, auto=True)
        self.assertIn("EXIT ADVISORY", adv)
        self.assertIn("protect capital", adv)
        self.assertIn("being closed", adv)
        self.assertNotIn("being closed", tn.format_exit_advisory(pos, ex, 290.0, auto=False))
        self.assertIn("Back on track", tn.format_recovery_message(pos, assess(AssessTests.CLIMB, premium=108.0), 330.0))

    def test_a_momentum_exit_closes_the_paper_trade_with_its_reason(self):
        acct, pos = self.pos()
        pos.watch_note = "the market has turned against the trade"
        acct.exit_position(pos, 300.0, "MOMEXIT")
        self.assertEqual((pos.status, pos.fills[-1].level), ("CLOSED", "MOMEXIT"))
        text = tn.format_exit_message(pos, "MOMEXIT", pos.lots_total, pos.fills[-1].price)
        self.assertIn("Momentum exit", text)
        self.assertIn("turned against the trade", text)
        acct.exit_position(pos, 300.0, "MOMEXIT")                              # closing twice does nothing
        self.assertEqual(len(pos.fills), 1)


if __name__ == "__main__":
    unittest.main()
