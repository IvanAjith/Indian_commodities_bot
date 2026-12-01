"""
Offline checks of the 1 Dec 2026 scoring changes: time-of-day volume, day-over-day open interest, and the common-sense gates.
Run:  python -m unittest test_scoring -v
"""
import datetime as dt
import json
import os
import tempfile
import unittest

import angelone_provider as ap
import config
import gates
import screener
from data_fetcher import OptionQuote, UnderlyingSnapshot

P = ap.AngelOneDataProvider


def candles(day, vols, start=9 * 60):
    """15-minute candles for one day: vols[i] is the volume of the candle starting at start+15*i."""
    out = []
    for i, v in enumerate(vols):
        m = start + 15 * i
        out.append([f"{day}T{m // 60:02d}:{m % 60:02d}:00+05:30", 100, 101, 99, 100, v])
    return out


def ten_days(today="2026-12-01", n=8, vols=None):
    # 09:00-23:30 = 58 candles; a light morning (09:00-15:30 = 26 candles at 100) and a heavy evening (32 candles at 300) -> morning share ~21%
    vols = vols or ([100] * 26 + [300] * 32)
    rows, d = [], dt.date.fromisoformat(today)
    for k in range(1, n + 1):
        rows += candles((d - dt.timedelta(days=k)).isoformat(), vols)
    return rows


class VolumeProfileTests(unittest.TestCase):
    def test_learns_the_shape_of_a_day(self):
        curves = P.curves_from_candles(ten_days(), "2026-12-01")
        self.assertEqual(len(curves), 8)
        total = 26 * 100 + 32 * 300
        self.assertAlmostEqual(P.share_at(curves, 9 * 60), 0.0)
        self.assertAlmostEqual(P.share_at(curves, 15 * 60 + 30), 26 * 100 / total, places=3)       # the morning is ~21% of the day
        self.assertAlmostEqual(P.share_at(curves, 23 * 60 + 30), 1.0)
        self.assertAlmostEqual(P.share_at(curves, 23 * 60 + 59), 1.0)
        mid = P.share_at(curves, 16 * 60 + 15)                                                      # half way through a 15-min candle: interpolated
        self.assertTrue(26 * 100 / total < mid < (26 * 100 + 6 * 300) / total)

    def test_too_few_or_broken_days_means_no_profile(self):
        self.assertIsNone(P.curves_from_candles(ten_days(n=3), "2026-12-01"))                       # fewer than 5 days
        self.assertIsNone(P.curves_from_candles([], "2026-12-01"))
        self.assertIsNone(P.curves_from_candles(ten_days(vols=[0] * 58), "2026-12-01"))             # no volume at all
        self.assertIsNone(P.curves_from_candles([["garbage"], [None, 1, 2, 3, 4, "x"]], "2026-12-01"))

    def test_today_and_short_days_are_left_out(self):
        rows = ten_days(n=6) + candles("2026-12-01", [999] * 20)                                    # today's partial day must not count
        rows += candles("2026-11-20", [100] * 10)                                                    # a half session must not count
        curves = P.curves_from_candles(rows, "2026-12-01")
        self.assertEqual(len(curves), 6)

    def test_time_adjusted_volume_ratio(self):
        self.addCleanup(setattr, config, "VOLUME_TIME_ADJUST", config.VOLUME_TIME_ADJUST)
        config.VOLUME_TIME_ADJUST = True
        avg = 1000.0
        # at 16:00 only ~21% of a normal day has traded; 250 traded so far is then a NORMAL day (ratio ~1.2), not a weak one (0.25)
        plain = screener._volume_score(250, avg, None)
        adj = screener._volume_score(250, avg, 0.21)
        self.assertAlmostEqual(plain[1], 0.25)
        self.assertGreater(adj[1], 1.1)
        self.assertGreater(adj[0], plain[0])
        self.assertAlmostEqual(adj[2], 0.25)                                                         # the raw ratio is kept for the journal
        # a tiny expected share can never inflate a score: the share has a floor and the ratio a cap
        floor = screener._volume_score(250, avg, 0.001)
        self.assertAlmostEqual(floor[1], 250 / (avg * config.VOLUME_PROFILE_MIN_SHARE))
        capped = screener._volume_score(5000, avg, 0.21)
        self.assertEqual(capped[1], config.VOLUME_RATIO_CAP)
        # without a learned share the old behaviour is kept exactly
        self.assertEqual(screener._volume_score(1500, avg, None)[:2], (70.0, 1.5))
        self.assertEqual(screener._volume_score(1500, 0, 0.5), (50.0, 1.0, 1.0))


class OiBaselineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.old_cwd = os.getcwd()
        os.chdir(self.tmp)
        self.addCleanup(os.chdir, self.old_cwd)
        self.p = object.__new__(P)
        self.p._oi_state, self.p._oi_dirty = None, False
        self.p._oi_close, self.p._oi_close_dirty = None, False
        self.p.oi_stats = {"prev_close": 0, "session": 0}
        self.today = dt.date.today().isoformat()
        self.yesterday = (dt.date.today() - dt.timedelta(days=1)).isoformat()

    def test_uses_yesterdays_last_reading_when_there_is_one(self):
        os.makedirs("state")
        json.dump({"days": {self.yesterday: {"111": 1000}}}, open("state/oi_close.json", "w"))
        pct, base = self.p._oi_change_pct("111", 1300)
        self.assertEqual((pct, base), (30.0, "prev_close"))

    def test_falls_back_to_the_first_reading_today(self):
        pct, base = self.p._oi_change_pct("222", 500)          # never seen yesterday
        self.assertEqual((pct, base), (0.0, "session"))
        pct2, base2 = self.p._oi_change_pct("222", 550)
        self.assertEqual((pct2, base2), (10.0, "session"))

    def test_saves_todays_readings_for_tomorrow_and_keeps_four_days(self):
        self.p._oi_close = {f"2026-11-{d:02d}": {"1": 1} for d in range(10, 16)}
        self.p._oi_change_pct("333", 777)
        self.p.flush_oi_baseline()
        saved = json.load(open("state/oi_close.json"))["days"]
        self.assertEqual(saved[self.today]["333"], 777)
        self.assertEqual(len(saved), 4)

    def test_a_threshold_that_fits_the_baseline(self):
        def snap(pct, base):
            mk = lambda t: OptionQuote("CRUDEOILM", "x", 7750.0, t, 300.0, 5000, pct, 0.0, 9999, 10, base)
            return UnderlyingSnapshot("CRUDEOILM", 7750.0, 7700.0, 100, 100.0, option_chain=[mk("CE"), mk("PE")])
        # +10%: a build-up measured since the first reading today, but only noise measured against yesterday
        self.assertEqual(screener._oi_signal(snap(10.0, "session"), "BULLISH")[0], "long_buildup")
        self.assertEqual(screener._oi_signal(snap(10.0, "prev_close"), "BULLISH")[0], "flat")
        sig, pts, info = screener._oi_signal(snap(20.0, "prev_close"), "BULLISH")
        self.assertEqual((sig, info["oi_base"], info["oi_change_pct"]), ("long_buildup", "prev_close", 20.0))


class GateTests(unittest.TestCase):
    def test_both_must_agree(self):
        up = {"ema_up_15m": True, "above_vwap": True}
        down = {"ema_up_15m": False, "above_vwap": False}
        mixed = {"ema_up_15m": True, "above_vwap": False}
        self.assertTrue(gates.intraday_agrees(up, "CE"))
        self.assertFalse(gates.intraday_agrees(up, "PE"))
        self.assertTrue(gates.intraday_agrees(down, "PE"))
        self.assertFalse(gates.intraday_agrees(down, "CE"))
        self.assertFalse(gates.intraday_agrees(mixed, "CE"))
        self.assertFalse(gates.intraday_agrees(mixed, "PE"))
        self.assertIn("bearish", gates.intraday_disagreement(up, "PE"))
        self.assertEqual(gates.intraday_disagreement(down, "PE"), "")

    def test_fails_open_without_data(self):
        for ctx in (None, {}, {"ema_up_15m": None, "above_vwap": None}):
            self.assertTrue(gates.intraday_agrees(ctx, "CE"), ctx)
            self.assertTrue(gates.intraday_agrees(ctx, "PE"), ctx)
        self.assertTrue(gates.intraday_agrees({"ema_up_15m": True, "above_vwap": None}, "CE"))     # one known field is judged, a missing one is not
        self.assertFalse(gates.intraday_agrees({"ema_up_15m": True, "above_vwap": None}, "PE"))

    def test_can_be_switched_off(self):
        old = config.REQUIRE_INTRADAY_AGREE
        config.REQUIRE_INTRADAY_AGREE = False
        try:
            self.assertTrue(gates.intraday_agrees({"ema_up_15m": True, "above_vwap": True}, "PE"))
        finally:
            config.REQUIRE_INTRADAY_AGREE = old


class AlertableTests(unittest.TestCase):
    """main.chain_alertable: can a commodity alert at all? (It decides which names are skipped between full scans.)"""

    def q(self, ltp, lot, vol=5000, oi=5000):
        return OptionQuote("X", "e", 100.0, "CE", ltp, oi, 0.0, 0.0, vol, lot)

    def snap(self, *quotes):
        return UnderlyingSnapshot("X", 100.0, 100.0, 1, 1.0, option_chain=list(quotes))

    def test_judges_cost_and_liquidity(self):
        import main
        cap = main.max_cost_per_lot()                                   # 20,000 with the Rs 4,000 loss cap
        self.assertTrue(main.chain_alertable(self.snap(self.q(300.0, 10))))          # CRUDEOILM-like: Rs 3,000 a lot
        self.assertFalse(main.chain_alertable(self.snap(self.q(300.0, 100))))        # CRUDEOIL-like: Rs 30,000 a lot - over the cap
        self.assertFalse(main.chain_alertable(self.snap(self.q(300.0, 10, vol=0, oi=0))))   # cheap but not trading (GOLD/SILVER-like)
        self.assertFalse(main.chain_alertable(self.snap(self.q(0.0, 10))))           # no price
        # one affordable, liquid strike anywhere in the window is enough
        self.assertTrue(main.chain_alertable(self.snap(self.q(300.0, 100), self.q(150.0, 100))))
        self.assertGreater(cap, 15000)

    def test_unknown_without_a_chain(self):
        import main
        self.assertIsNone(main.chain_alertable(UnderlyingSnapshot("X", 1.0, 1.0, 1, 1.0)))
        self.assertIsNone(main.chain_alertable(self.snap()))


class ScoreboardTests(unittest.TestCase):
    def result(self, bias, score, rsi, gap, oi="flat", vol=0.6):
        from screener import ScreenResult
        return ScreenResult(symbol="NATGASMINI", bias=bias, score=score, spot=319.0, rsi_value=rsi, volume_ratio=vol, oi_signal=oi,
                            iv_pct=50.0, trigger_reasons=[], notes="", trend={"ema_gap_pct": gap},
                            parts={"mom": 70.0, "vol": 30.0, "oi": 45.0})

    def test_explains_a_bounce_inside_a_downtrend(self):
        import main
        text = "\n".join(main.scoreboard_lines([self.result("BEARISH", 52.0, 38.0, -1.8)], dormant={"GOLD": True}))
        self.assertIn("favours a put", text)
        self.assertIn("score 52 of the 70 needed", text)
        self.assertIn("daily EMA9 below EMA20", text)
        self.assertIn("bounce inside a downtrend gives no call", text)
        self.assertIn("Skipped", text)
        self.assertNotIn("<", text)                                                  # safe inside Telegram HTML

    def test_neutral_and_dormant(self):
        import main
        neutral = "\n".join(main.scoreboard_lines([self.result("NEUTRAL", 40.0, 50.0, 0.2)]))
        self.assertIn("no clean daily trend", neutral)
        self.assertEqual(main.scoreboard_lines([]), [])
        hidden = "\n".join(main.scoreboard_lines([self.result("BEARISH", 52.0, 38.0, -1.8)], dormant={"NATGASMINI": True}))
        self.assertNotIn("NATGASMINI:", hidden)                                      # a name that cannot alert is not listed as a miss


if __name__ == "__main__":
    unittest.main()
