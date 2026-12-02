"""
Offline checks of the commodity day: the evening->night hand-over, the 23:15 square-off, stale positions, expiry, the /com Telegram
commands and the guard that keeps this bot out of the NSE bot's hours.   Run:  python -m unittest test_carry -v
"""
import datetime as dt
import os
import tempfile
import unittest
from unittest import mock

import config
import isolation
import telegram_notifier as tn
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


def at(hhmm, day=None):
    return REAL_DT.combine(day or dt.date.today(), REAL_DT.strptime(hhmm, "%H:%M").time())


def idea(expiry, symbol="CRUDEOIL", entry=100.0):
    return TradeIdea(symbol=symbol, option_type="CE", strike=5800.0, expiry=expiry, bias="BULLISH", entry=entry,
                     target1=round(entry * 1.15, 2), target2=round(entry * 1.3, 2), target3=round(entry * 1.5, 2),
                     stoploss=round(entry * 0.82, 2), score=75.0, rationale="t", reasons=["r"], lot_size=100, n_targets=3,
                     context={"is_index": True, "entry_clock": "16:00"})


class DayTests(unittest.TestCase):
    def setUp(self):
        _saved = config.PAPER_CORRECTIONS
        config.PAPER_CORRECTIONS = []          # the manual ledger corrections belong to one real day, not to these tests
        self.addCleanup(setattr, config, "PAPER_CORRECTIONS", _saved)
        self.tmp = tempfile.mkdtemp()
        self._cwd = os.getcwd()
        os.chdir(self.tmp)
        self.state = os.path.join(self.tmp, "state", "positions.json")
        self.far = (dt.date.today() + dt.timedelta(days=20)).strftime("%d%b%Y").upper()
        self.addCleanup(config.apply_session, config.DEFAULT_SESSION)
        self.addCleanup(os.chdir, self._cwd)

    def account(self):
        return PaperTradingAccount(log_file=os.path.join(self.tmp, "p.csv"))

    # ---- the day's shape ------------------------------------------------------------------------------------------
    def test_sessions_shape(self):
        s = config.SESSIONS
        self.assertEqual(list(s), ["evening", "night"])
        self.assertEqual(s["evening"]["open"], "15:30")                   # after the NSE bot's 15:12 end and the 15:20 guard
        self.assertGreater(s["evening"]["open"], config.NSE_QUIET_WINDOW[1])
        self.assertIsNone(s["evening"]["square_off"])
        self.assertFalse(s["evening"]["final"])
        self.assertEqual((s["night"]["no_alerts_after"], s["night"]["square_off"], s["night"]["final"]), ("21:45", "23:15", True))
        self.assertLessEqual(s["evening"]["end"], s["night"]["open"])
        # the last alert leaves at least 90 minutes before the square-off
        h = lambda x: int(x[:2]) * 60 + int(x[3:])
        self.assertGreaterEqual(h(s["night"]["square_off"]) - h(config.day_last_cutoff()), 90)
        for name, v in s.items():                                          # each job fits GitHub's 6-hour limit
            self.assertLess(h(v["end"]) - h(v["open"]), 358, name)
        self.assertEqual((config.session_for_clock("15:31"), config.session_for_clock("21:31")), ("evening", "night"))

    def test_a_run_may_only_start_inside_commodity_hours(self):
        st = config.startable_session
        for odd in ("00:30", "03:00", "09:15", "14:00", "15:10", "23:25", "23:45"):
            self.assertIsNone(st(odd), odd)                   # a mis-set timer starts nothing
        self.assertEqual((st("15:20"), st("15:30"), st("21:10"), st("21:22"), st("21:26")), ("evening", "evening", "evening", "evening", "night"))
        self.assertEqual((st("21:30"), st("23:10")), ("night", "night"))
        # whatever may start never falls inside the NSE bot's hours
        for hhmm in ("15:20", "15:30", "21:30"):
            self.assertFalse(isolation.in_nse_hours(at(hhmm, dt.date(2026, 11, 30))))

    def test_apply_session_sets_square_off_only_for_night(self):
        config.apply_session("night")
        self.assertEqual((config.FORCE_EXIT_TIME, config.FINAL_SESSION, config.NO_ALERTS_AFTER), ("23:15", True, "21:45"))
        config.apply_session("evening")
        self.assertEqual((config.FORCE_EXIT_TIME, config.FINAL_SESSION), (None, False))

    # ---- square-off -------------------------------------------------------------------------------------------------
    def test_night_squares_off_at_2315_and_not_before(self):
        config.apply_session("night")
        a = self.account()
        pos = a.open_trade(idea(self.far))
        with fake_clock(at("23:14")):
            a.mark_to_market("CRUDEOIL", "CE", 5800.0, 105.0)
        self.assertEqual(pos.status, "OPEN")
        with fake_clock(at("23:15")):
            a.mark_to_market("CRUDEOIL", "CE", 5800.0, 105.0)
        self.assertEqual((pos.status, pos.fills[-1].level), ("CLOSED", "TIME"))

    def test_evening_never_squares_off(self):
        config.apply_session("evening")
        a = self.account()
        pos = a.open_trade(idea(self.far))
        for hh in ("16:00", "21:24", "23:20"):
            with fake_clock(at(hh)):
                a.mark_to_market("CRUDEOIL", "CE", 5800.0, 105.0)
            self.assertEqual(pos.status, "OPEN", hh)

    # ---- hand-over evening -> night ---------------------------------------------------------------------------------
    def test_handover_round_trip_keeps_everything(self):
        a = self.account()
        pos = a.open_trade(idea(self.far))
        a.mark_to_market("CRUDEOIL", "CE", 5800.0, 118.0)       # T1 hit -> partial fill, stop moves to cost
        self.assertEqual(pos.status, "PARTIAL")
        a.open_trade(idea(self.far, "GOLDM", 50.0), shadow=True)
        closed = a.open_trade(idea(self.far, "SILVER", 80.0))
        a.mark_to_market("SILVER", "CE", 5800.0, 10.0)           # stopped out -> must NOT be handed over
        self.assertEqual(closed.status, "CLOSED")
        self.assertEqual(a.save_state(self.state), 2)

        b = self.account()
        self.assertEqual(b.load_state(self.state), 3)            # the 2 live ones + today's closed trade (so /comtrades still lists it)
        self.assertEqual(b.load_state(self.state), 0)            # loading twice does not duplicate
        r = next(p for p in b.open_positions if p.symbol == "CRUDEOIL")
        self.assertEqual((r.status, r.lots_remaining, r.booked_levels, r.stoploss), (pos.status, pos.lots_remaining, pos.booked_levels, pos.stoploss))
        self.assertTrue(r.t1_alerted)
        self.assertAlmostEqual(b.capital, a.capital)
        b.mark_to_market("CRUDEOIL", "CE", 5800.0, 131.0)
        self.assertIn("T2", r.booked_levels)

    def test_stale_positions_from_an_earlier_day_are_closed(self):
        a = self.account()
        pos = a.open_trade(idea(self.far))
        pos.opened_at = (dt.datetime.now() - dt.timedelta(days=1)).isoformat(timespec="seconds")
        pos.last_price = 97.0
        fresh = a.open_trade(idea(self.far, "GOLD", 120.0))
        a.save_state(self.state)
        b = self.account()
        b.load_state(self.state)
        self.assertEqual(b.close_stale(), 1)
        by = {p.symbol: p for p in b.open_positions}
        self.assertEqual((by["CRUDEOIL"].status, by["CRUDEOIL"].fills[-1].level), ("CLOSED", "TIME"))
        self.assertEqual(by["GOLD"].status, "OPEN")              # opened today: kept

    def test_unreadable_state_is_not_fatal(self):
        os.makedirs(os.path.dirname(self.state))
        with open(self.state, "w") as fh:
            fh.write("{not json")
        self.assertEqual(self.account().load_state(self.state), 0)

    # ---- expiry -----------------------------------------------------------------------------------------------------
    def test_expiry_exit_and_expired_found_later(self):
        a = self.account()
        today = dt.date.today().strftime("%d%b%Y").upper()
        pos = a.open_trade(idea(today))
        self.assertFalse(a.is_expired(pos, at("09:30")))
        self.assertTrue(a.is_expired(pos, at(a.expiry_exit_clock())))
        old = a.open_trade(idea((dt.date.today() - dt.timedelta(days=1)).strftime("%d%b%Y").upper(), "GOLD", 90.0))
        old.last_price = 88.0
        self.assertEqual(a.settle_expired_at_last_price(), 1)
        self.assertEqual(old.fills[-1].level, "EXPIRY")


class GuardTests(unittest.TestCase):
    def test_nse_hours_are_off_limits_on_weekdays_only(self):
        mon = dt.date(2026, 11, 30)          # a Monday
        sat = dt.date(2026, 12, 5)
        for hhmm, expected in (("08:59", False), ("09:00", True), ("12:00", True), ("15:19", True), ("15:20", False),
                               ("15:30", False), ("22:00", False)):
            self.assertEqual(isolation.in_nse_hours(at(hhmm, mon)), expected, hhmm)
        self.assertFalse(isolation.in_nse_hours(at("12:00", sat)))

    def test_refuses_quietly_inside_nse_hours(self):
        with mock.patch.object(isolation, "in_nse_hours", return_value=True):
            with self.assertRaises(SystemExit) as cm:
                isolation.refuse_during_nse_hours("test")
            self.assertIn("NSE bot", str(cm.exception))
        with mock.patch.object(isolation, "in_nse_hours", return_value=False):
            isolation.refuse_during_nse_hours("test")

    def test_credentials_come_from_mcx_names_only(self):
        import angelone_provider as ap
        env = {"ANGELONE_API_KEY": "x", "ANGELONE_CLIENT_CODE": "x", "ANGELONE_PIN": "x", "ANGELONE_TOTP_SECRET": "x",
               "TB_TELEGRAM_TOKEN": "x", "TB_TELEGRAM_CHAT_ID": "x"}
        with mock.patch.dict(os.environ, env, clear=True):
            with self.assertRaises(RuntimeError):
                ap._require_credentials()
            self.assertEqual(tn._get_credentials(), ("", ""))


class CommandTests(unittest.TestCase):
    P = {"trades": lambda a: f"TRADES[{a}]", "pnl": lambda a: "PNL", "status": lambda a: "STATUS", "help": lambda a: "HELP",
         "add": lambda a: f"ADD[{a}]", "close": lambda a: f"CLOSE[{a}]", "start": lambda a: "HELP"}

    def test_com_forms_are_answered(self):
        r = tn.route_command
        self.assertEqual(r("/comtrades", self.P), "TRADES[]")
        self.assertEqual(r("/compnl", self.P), "PNL")
        self.assertEqual(r("/COMSTATUS", self.P), "STATUS")
        self.assertEqual(r("/comadd CRUDEOIL 5800 CE 120.5", self.P), "ADD[CRUDEOIL 5800 CE 120.5]")
        self.assertEqual(r("/comclose GOLD 101", self.P), "CLOSE[GOLD 101]")
        self.assertEqual(r("/com trades", self.P), "TRADES[]")                  # the spaced form
        self.assertEqual(r("/com add GOLD 1 CE 2", self.P), "ADD[GOLD 1 CE 2]")
        self.assertEqual(r("/com", self.P), "HELP")
        self.assertEqual(r("/comtrades@my_bot", self.P), "TRADES[]")

    def _shared(self):
        saved = config.DEDICATED_TELEGRAM
        config.DEDICATED_TELEGRAM = False
        self.addCleanup(setattr, config, "DEDICATED_TELEGRAM", saved)

    def test_dedicated_chat_answers_plain_commands_and_lists_only_those(self):
        config.DEDICATED_TELEGRAM = True
        self.assertEqual(tn.route_command("/trades", self.P), "TRADES[]")
        self.assertEqual(tn.route_command("/comtrades", self.P), "TRADES[]")      # the old form still works
        self.assertIsNone(tn.route_command("/start", self.P))
        text = tn.commands_help_text()
        self.assertIn("/trades", text)
        self.assertNotIn("Indian", text)
        self.assertNotIn("/comtrades", text)

    def test_plain_forms_are_the_nse_bots_and_only_get_a_hint(self):
        self._shared()
        out = tn.route_command("/trades", self.P)
        self.assertIn("Indian-market", out)
        self.assertIn("/comtrades", out)
        self.assertNotIn("TRADES[", out)
        self.assertIn("/compnl", tn.route_command("/pnl", self.P))
        self.assertIsNone(tn.route_command("/start", self.P))                    # first-time /start: stay quiet

    def test_unknown_text_is_silent(self):
        for t in ("hello", "/commands", "/compare", "/comfoo", "", "/", "/com foo"):
            self.assertIsNone(tn.route_command(t, self.P), t)

    def test_pinned_message_lists_both_markets(self):
        self._shared()
        text = tn.commands_help_text()
        for cmd in ("/trades", "/pnl", "/status", "/summary", "/help", "/add ", "/close ", "/seen ",
                    "/comtrades", "/compnl", "/comstatus", "/comsummary", "/comhelp", "/comadd ", "/comclose ", "/comseen "):
            self.assertIn(cmd, text, cmd)
        self.assertLess(len(text), 3900)                       # fits one Telegram message

    def test_messages_are_tagged(self):
        self.assertTrue(tn.tagged("hello").startswith(config.TELEGRAM_TAG))
        self.assertEqual(tn.tagged(tn.tagged("hello")), tn.tagged("hello"))     # never doubled

    def test_old_messages_are_ignored_and_new_ones_answered(self):
        import time
        sent = []
        updates = {"result": [
            {"update_id": 1, "message": {"text": "/comtrades", "chat": {"id": 7}, "date": int(time.time()) - 3600}},
            {"update_id": 2, "message": {"text": "/compnl", "chat": {"id": 7}, "date": int(time.time())}},
            {"update_id": 3, "message": {"text": "/compnl", "chat": {"id": 999}, "date": int(time.time())}},   # someone else
        ]}
        resp = mock.Mock(); resp.json.return_value = updates; resp.raise_for_status = lambda: None
        with mock.patch.object(tn, "_get_credentials", return_value=("tok", "7")), \
             mock.patch.object(tn.requests, "get", return_value=resp), \
             mock.patch.object(tn, "send_telegram_message", side_effect=lambda t: sent.append(t) or True):
            new_offset = tn.poll_status_requests(None, self.P)
        self.assertEqual(sent, ["PNL"])
        self.assertEqual(new_offset, 4)


if __name__ == "__main__":
    unittest.main()
