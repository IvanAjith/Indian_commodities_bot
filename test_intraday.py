"""
Offline checks of the INTRADAY MOMENTUM signal (intraday.py) on designed 5-minute candles. Run:  python -m unittest test_intraday -v

Scenario: three prior days drift down 100 -> 96 (a daily downtrend), today is flat at 96 until 15:30, then the "tail" under test is played.
"""
import datetime as dt
import math
import unittest

import config
import intraday

BASE = dt.date(2026, 12, 1)


def day_rows(day, path, vol=100, wiggle=0.07):
    rows, prev = [], path[0]
    for i, c in enumerate(path):
        t = dt.datetime.combine(day, dt.time(9, 0)) + dt.timedelta(minutes=5 * i)
        o = prev
        rows.append([t.strftime("%Y-%m-%dT%H:%M:00+05:30"), o, max(o, c) + wiggle, min(o, c) - wiggle, c, vol])
        prev = c
    return rows


def ramp(a, b, n, wave=0.16):
    return [a + (b - a) * i / max(n - 1, 1) + wave * math.sin(i * 1.3) for i in range(n)]


def scenario(tail, n_prior_days=3, prior=(100.0, 96.0)):
    rows = []
    for k in range(n_prior_days, 0, -1):
        a = prior[0] + (prior[1] - prior[0]) * (n_prior_days - k) / n_prior_days
        b = prior[0] + (prior[1] - prior[0]) * (n_prior_days - k + 1) / n_prior_days
        rows += day_rows(BASE - dt.timedelta(days=k), ramp(a, b, 174))
    morning = [96 + 0.05 * math.sin(i / 3) for i in range(78)]
    return rows + day_rows(BASE, morning + tail)


N = 36            # three hours of 5-minute candles after 15:30


class IntradayTests(unittest.TestCase):
    def ev(self, tail, bias="BEARISH", vol=1.2, oi="flat", **kw):
        d = {}
        sig = intraday.evaluate("CRUDEOILM", scenario(tail, **kw), daily_bias=bias, volume_ratio=vol, oi_signal=oi, diag=d)
        return sig, d.get("text", "")

    def test_a_bounce_inside_a_downtrend_gives_a_labelled_counter_trend_call(self):
        sig, text = self.ev(ramp(96, 97.44, N))
        self.assertIsNotNone(sig)
        self.assertEqual(sig.bias, "BULLISH")
        self.assertTrue(sig.counter_trend)
        self.assertGreaterEqual(sig.score, config.INTRADAY_ALERT_SCORE)
        self.assertGreaterEqual(sig.impulse_atr, config.INTRADAY_IMPULSE_ATR_COUNTER)
        self.assertTrue(any("COUNTER-TREND" in r for r in sig.reasons))
        self.assertTrue(text.startswith("CALL SIGNAL"))

    def test_a_smaller_bounce_against_the_daily_trend_is_not_enough(self):
        sig, text = self.ev(ramp(96, 97.0, N))
        self.assertIsNone(sig)
        self.assertIn("scores", text)                                   # it qualified on the rules but not on the score
        # the same move WITH the daily trend clears the lower bar
        sig2, _ = self.ev(ramp(96, 97.0, N), bias="BULLISH")
        self.assertIsNotNone(sig2)
        self.assertFalse(sig2.counter_trend)

    def test_a_sharp_drop_gives_a_put_but_only_while_it_makes_new_lows(self):
        drop = ramp(96, 94.56, N)
        making_lows = drop + [drop[-1] - 0.3, drop[-1] - 0.6, drop[-1] - 0.9]      # the latest bars keep breaking lower
        sig, _ = self.ev(making_lows, bias="BEARISH")
        self.assertIsNotNone(sig)
        self.assertEqual((sig.bias, sig.counter_trend), ("BEARISH", False))
        sig2, _ = self.ev(making_lows, bias="BULLISH")                           # the same drop against a bullish daily trend: a counter-trend put
        self.assertTrue(sig2 is None or sig2.counter_trend)
        # after the drop the market bounces back up: the latest bar is no longer a new low, so there is no put (the bot does not sell the bottom)
        low = drop[-1] - 0.9
        bounced = drop + [low, low + 0.8, low + 1.3, low + 1.6]
        none, text = self.ev(bounced, bias="BEARISH")
        self.assertIsNone(none)
        self.assertTrue("not yet broken" in text or "not aligned" in text or "only" in text, text)

    def test_nothing_in_a_flat_market(self):
        sig, text = self.ev([96 + 0.05 * math.sin(i / 3) for i in range(N)])
        self.assertIsNone(sig)
        self.assertTrue("only" in text or "not aligned" in text, text)

    def test_never_chases_a_spike(self):
        sig, text = self.ev([96] * (N - 6) + ramp(96, 99.84, 6))
        self.assertIsNone(sig)
        self.assertIn("spike", text)

    def test_needs_real_activity(self):
        sig, text = self.ev(ramp(96, 97.44, N), vol=0.5)
        self.assertIsNone(sig)
        self.assertIn("volume", text)

    def test_open_interest_must_not_point_the_other_way(self):
        sig, text = self.ev(ramp(96, 97.44, N), oi="short_buildup")
        self.assertIsNone(sig)
        self.assertIn("open interest", text)
        agree, _ = self.ev(ramp(96, 97.44, N), oi="short_covering", vol=1.5)
        flat, _ = self.ev(ramp(96, 97.44, N), oi="flat", vol=1.5)
        self.assertGreater(agree.score, flat.score)                      # agreeing open interest scores higher

    def test_not_enough_data_means_no_call(self):
        d = {}
        self.assertIsNone(intraday.evaluate("X", scenario(ramp(96, 97.44, N))[:30], diag=d))
        self.assertIn("not enough", d["text"])
        self.assertIsNone(intraday.evaluate("X", None))
        self.assertIsNone(intraday.evaluate("X", [["bad"], [None, 1, 2]]))
        # only 20 minutes of today's candles
        self.assertIsNone(intraday.evaluate("X", scenario([])[:-74] + day_rows(BASE, [96] * 4)[:0]))

    def test_the_scoreboard_shows_how_close_it_was(self):
        import main
        from screener import ScreenResult
        r = ScreenResult(symbol="NATGASMINI", bias="BEARISH", score=52.0, spot=319.0, rsi_value=38.0, volume_ratio=0.9, oi_signal="flat", iv_pct=50.0,
                         trigger_reasons=[], notes="", trend={"ema_gap_pct": -1.8}, parts={"mom": 70.0, "vol": 30.0, "oi": 45.0})
        sig, text = self.ev(ramp(96, 97.0, N))
        lines = "\n".join(main.scoreboard_lines([r], intraday_notes={"NATGASMINI": text}))
        self.assertIn("intraday momentum", lines)
        self.assertIn("scores", lines)
        self.assertNotIn("<", lines)


if __name__ == "__main__":
    unittest.main()
