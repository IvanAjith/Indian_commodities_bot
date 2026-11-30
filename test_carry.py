"""
Offline checks of the "no square-off, carry positions between sessions" behaviour and of the isolation guard.
Run:  python -m unittest test_carry -v
"""
import datetime as dt
import os
import tempfile
import unittest
from unittest import mock

import config
import isolation
from paper_trader import PaperTradingAccount
from strategy import TradeIdea


REAL_DT = dt.datetime


def fake_clock(when):
    """Patch paper_trader's clock to a fixed moment (a datetime subclass, so strptime/combine/etc. keep working)."""
    class FakeDT(REAL_DT):
        @classmethod
        def now(cls, tz=None):
            return when
    return mock.patch("paper_trader.dt.datetime", FakeDT)


def idea(expiry, symbol="CRUDEOIL", entry=100.0):
    return TradeIdea(symbol=symbol, option_type="CE", strike=5800.0, expiry=expiry, bias="BULLISH", entry=entry,
                     target1=round(entry * 1.15, 2), target2=round(entry * 1.3, 2), target3=round(entry * 1.5, 2),
                     stoploss=round(entry * 0.82, 2), score=75.0, rationale="t", reasons=["r"], lot_size=100, n_targets=3,
                     context={"is_index": True, "session": "morning", "entry_clock": "10:00"})


def account(tmp):
    return PaperTradingAccount(log_file=os.path.join(tmp, "p.csv"))


class CarryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._cwd = os.getcwd()
        os.chdir(self.tmp)   # the journal / results files go to a throw-away folder
        self.state = os.path.join(self.tmp, "state", "positions.json")
        self.far = (dt.date.today() + dt.timedelta(days=20)).strftime("%d%b%Y").upper()

    def tearDown(self):
        os.chdir(self._cwd)

    def test_no_square_off_anywhere(self):
        self.assertIsNone(config.FORCE_EXIT_TIME)
        for name in config.SESSIONS:
            self.assertNotIn("square_off", config.SESSIONS[name])
        a = account(self.tmp)
        pos = a.open_trade(idea(self.far))
        # prices drift but stay between the stop and T1; every clock time of the day must leave the position open
        for hh in ("14:55", "15:10", "22:50", "23:29"):
            when = REAL_DT.combine(dt.date.today(), REAL_DT.strptime(hh, "%H:%M").time())
            with fake_clock(when):
                a.mark_to_market("CRUDEOIL", "CE", 5800.0, 105.0)
            self.assertEqual(pos.status, "OPEN", hh)
            self.assertEqual(pos.lots_remaining, pos.lots_total)

    def test_state_round_trip_keeps_everything(self):
        a = account(self.tmp)
        pos = a.open_trade(idea(self.far))
        a.mark_to_market("CRUDEOIL", "CE", 5800.0, 118.0)       # hits T1 -> a partial fill, stop moves to cost
        self.assertEqual(pos.status, "PARTIAL")
        silent = a.open_trade(idea(self.far, "GOLDM", 50.0), shadow=True)
        closed = a.open_trade(idea(self.far, "SILVER", 80.0))
        a.mark_to_market("SILVER", "CE", 5800.0, 10.0)           # stopped out -> must NOT be carried
        self.assertEqual(closed.status, "CLOSED")
        self.assertEqual(a.save_state(self.state), 2)

        b = account(self.tmp)
        self.assertEqual(b.load_state(self.state), 2)
        self.assertEqual(b.load_state(self.state), 0)            # loading twice does not duplicate
        r = next(p for p in b.open_positions if p.symbol == "CRUDEOIL")
        self.assertEqual((r.status, r.lots_remaining, r.booked_levels, r.stoploss), (pos.status, pos.lots_remaining, pos.booked_levels, pos.stoploss))
        self.assertEqual(len(r.fills), 1)
        self.assertEqual(r.fills[0].level, "T1")
        self.assertTrue(r.t1_alerted)
        self.assertTrue(next(p for p in b.shadow_positions).shadow)
        self.assertAlmostEqual(b.capital, a.capital)
        # the restored position keeps being managed: T2 now books the next lot
        b.mark_to_market("CRUDEOIL", "CE", 5800.0, 131.0)
        self.assertIn("T2", r.booked_levels)

    def test_expiry_is_the_only_time_exit(self):
        a = account(self.tmp)
        today = dt.date.today().strftime("%d%b%Y").upper()
        pos = a.open_trade(idea(today))
        exit_clock = a.expiry_exit_clock()
        before = dt.datetime.combine(dt.date.today(), dt.time(9, 30))
        after = dt.datetime.combine(dt.date.today(), dt.datetime.strptime(exit_clock, "%H:%M").time())
        self.assertFalse(a.is_expired(pos, before))
        self.assertTrue(a.is_expired(pos, after))
        with fake_clock(after):
            a.mark_to_market("CRUDEOIL", "CE", 5800.0, 104.0)
        self.assertEqual((pos.status, pos.fills[-1].level), ("CLOSED", "EXPIRY"))

    def test_position_found_after_expiry_is_settled_at_last_price(self):
        a = account(self.tmp)
        yesterday = (dt.date.today() - dt.timedelta(days=1)).strftime("%d%b%Y").upper()
        pos = a.open_trade(idea(yesterday))
        pos.last_price = 90.0
        a.save_state(self.state)
        b = account(self.tmp)
        b.load_state(self.state)
        self.assertEqual(b.settle_expired_at_last_price(), 1)
        p = b.open_positions[0]
        self.assertEqual((p.status, p.fills[-1].level), ("CLOSED", "EXPIRY"))
        self.assertLess(p.fills[-1].price, 90.0)                  # exit slippage applied like any other exit

    def test_unreadable_state_is_not_fatal(self):
        os.makedirs(os.path.dirname(self.state))
        open(self.state, "w").write("{not json")
        self.assertEqual(account(self.tmp).load_state(self.state), 0)

    def test_sessions_are_contiguous_and_cover_the_day(self):
        s = config.SESSIONS
        self.assertEqual(config.session_for_clock("09:00"), "morning")
        self.assertEqual(config.session_for_clock("15:00"), "afternoon")
        self.assertEqual(config.session_for_clock("21:30"), "night")
        self.assertLessEqual(s["morning"]["end"], s["afternoon"]["open"])
        self.assertLessEqual(s["afternoon"]["end"], s["night"]["open"])
        for name, v in s.items():                                  # each fits GitHub's 6-hour job limit
            h0, m0 = map(int, v["open"].split(":"))
            h1, m1 = map(int, v["end"].split(":"))
            self.assertLess((h1 * 60 + m1) - (h0 * 60 + m0), 358, name)


class IsolationTests(unittest.TestCase):
    def test_refuses_the_nse_bots_telegram_token(self):
        with mock.patch.dict(os.environ, {"MCX_TELEGRAM_TOKEN": "abc", "TB_TELEGRAM_TOKEN": "abc"}):
            with self.assertRaises(RuntimeError):
                isolation.assert_isolated()

    def test_refuses_the_nse_bots_api_key(self):
        with mock.patch.dict(os.environ, {"MCX_ANGELONE_API_KEY": "k", "ANGELONE_API_KEY": "k"}):
            with self.assertRaises(RuntimeError):
                isolation.assert_isolated()

    def test_different_credentials_are_fine(self):
        with mock.patch.dict(os.environ, {"MCX_TELEGRAM_TOKEN": "a", "TB_TELEGRAM_TOKEN": "b",
                                          "MCX_ANGELONE_API_KEY": "k1", "ANGELONE_API_KEY": "k2"}):
            isolation.assert_isolated()

    def test_never_reads_the_nse_bots_variable_names(self):
        import angelone_provider as ap
        import telegram_notifier as tn
        env = {"ANGELONE_API_KEY": "x", "ANGELONE_CLIENT_CODE": "x", "ANGELONE_PIN": "x", "ANGELONE_TOTP_SECRET": "x",
               "TB_TELEGRAM_TOKEN": "x", "TB_TELEGRAM_CHAT_ID": "x"}
        with mock.patch.dict(os.environ, env, clear=True):
            with self.assertRaises(RuntimeError):
                ap._require_credentials()
            self.assertEqual(tn._get_credentials(), ("", ""))


if __name__ == "__main__":
    unittest.main()
