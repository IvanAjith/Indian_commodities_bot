"""
Offline checks of the INTRADAY ENGINE (intraday.py) on designed 5-minute candles. Run:  python -m unittest test_intraday -v

Every scenario: three prior days drift between two levels, today is flat until 15:30, then the "tail" under test is played. A tail element is a close or a
full (open, high, low, close) bar, so rejection candles can be designed exactly.
"""
import datetime as dt
import math
import os
import tempfile
import unittest
from unittest import mock

import config
import intraday
from data_fetcher import MockDataProvider
from paper_trader import PaperTradingAccount
from screener import ScreenResult
from strategy import TradeIdea, build_trade_idea

BASE = dt.date(2026, 12, 1)
W = 0.22          # wiggle bigger than the per-candle slope, so some candles go against the move like a real market


def day_rows(day, path, vols=None, wiggle=0.07):
    rows, prev = [], path[0]
    for i, c in enumerate(path):
        t = dt.datetime.combine(day, dt.time(9, 0)) + dt.timedelta(minutes=5 * i)
        v = vols[i] if vols else 100
        if isinstance(c, tuple):
            o, h, l, c = c
            rows.append([t.strftime("%Y-%m-%dT%H:%M:00+05:30"), o, h, l, c, v])
            prev = c
            continue
        rows.append([t.strftime("%Y-%m-%dT%H:%M:00+05:30"), prev, max(prev, c) + wiggle, min(prev, c) - wiggle, c, v])
        prev = c
    return rows


def ramp(a, b, n, wave=0.16):
    return [a + (b - a) * i / max(n - 1, 1) + wave * math.sin(i * 1.3) for i in range(n)]


def scenario(tail, prior=(100.0, 96.0), flat_at=None, tail_vols=None, wiggle=0.07, morning_wave=0.05):
    rows = []
    for k in range(3, 0, -1):
        a = prior[0] + (prior[1] - prior[0]) * (3 - k) / 3
        b = prior[0] + (prior[1] - prior[0]) * (3 - k + 1) / 3
        rows += day_rows(BASE - dt.timedelta(days=k), ramp(a, b, 174, wave=0.16 if wiggle >= 0.05 else 0.0), wiggle=wiggle)
    lvl = prior[1] if flat_at is None else flat_at
    morning = [lvl + morning_wave * math.sin(i / 3) for i in range(78)]
    vols = [100] * 78 + (tail_vols or [100] * len(tail))
    return rows + day_rows(BASE, morning + tail, vols, wiggle=wiggle)


N = 36            # three hours of 5-minute candles after 15:30
BOUNCE = ramp(96, 97.44, N)                                                       # +1.5% in 3 hours, against a daily downtrend
PULLBACK = ramp(100, 101.2, 24, wave=0.05) + ramp(101.2, 100.45, 12, wave=0.04) + ramp(100.45, 101.3, 6, wave=0.0)
LEVEL = [99.6 + 0.1 * math.sin(i / 2) for i in range(30)] + ramp(99.6, 100.6, 16, wave=W)
LEVEL_VOLS = [100] * 41 + [300, 380, 420, 450, 480]
RECLAIM = ramp(96, 95.0, 12, wave=W) + [95.45 + 0.08 * math.sin(i) for i in range(34)] + [95.65, 95.8, 95.95, 96.05]
RALLY = ramp(96, 100.2, 26, wave=0.30)
REJECT = [(100.1, 100.95, 100.05, 100.15), (100.15, 100.9, 99.95, 100.0)]          # spikes up and closes back down: an upper-wick rejection
REJECT_VOLS = [100] * 26 + [300, 320]                                              # ... on a surge of volume, as a real reversal has


class EngineTests(unittest.TestCase):
    def ev(self, rows, bias="NEUTRAL", vol=1.2, oi="flat", **kw):
        d = {}
        sig = intraday.evaluate("CRUDEOILM", rows, daily_bias=bias, volume_ratio=vol, oi_signal=oi, diag=d, **kw)
        return sig, d

    # ---- each strategy fires on its own designed market -------------------------------------------------------------------
    def test_breakout_in_a_bounce_against_the_daily_trend(self):
        sig, d = self.ev(scenario(BOUNCE), "BEARISH")
        self.assertIsNotNone(sig)
        self.assertEqual((sig.bias, sig.counter_trend), ("BULLISH", True))
        self.assertIn("breakout", sig.triggers)
        self.assertGreaterEqual(sig.score, config.INTRADAY_ALERT_SCORE)
        self.assertTrue(any("AGAINST" in r for r in sig.reasons))
        self.assertTrue(d["text"].startswith("CALL SIGNAL"))

    def test_trend_pullback(self):
        sig, d = self.ev(scenario(PULLBACK, prior=(92, 100), flat_at=100), "BULLISH")
        self.assertIsNotNone(sig)
        self.assertIn("pullback", sig.triggers)
        self.assertFalse(sig.counter_trend)
        self.assertEqual(d["up"]["pullback"], "fired")

    def test_level_breakout_needs_the_volume_surge(self):
        sig, _ = self.ev(scenario(LEVEL, prior=(96, 100), flat_at=99.6, tail_vols=LEVEL_VOLS), vol=1.3)
        self.assertIsNotNone(sig)
        self.assertIn("levelbreak", sig.triggers)
        self.assertTrue(any("broke" in r and "high" in r for r in sig.reasons))
        _, d = self.ev(scenario(LEVEL, prior=(96, 100), flat_at=99.6), vol=1.3)          # same break, no volume surge
        self.assertIn("volume did not surge", d["up"]["levelbreak"])

    def test_vwap_reclaim(self):
        sig, _ = self.ev(scenario(RECLAIM, prior=(97, 96)), "NEUTRAL", vol=1.4)
        self.assertIsNotNone(sig)
        self.assertIn("vwapflip", sig.triggers)

    def test_exhaustion_fade_sells_a_rally_in_a_daily_downtrend(self):
        sig, d = self.ev(scenario(RALLY + REJECT, tail_vols=REJECT_VOLS), "BEARISH")
        self.assertIsNotNone(sig, d.get("text"))
        self.assertEqual(sig.bias, "BEARISH")
        self.assertIn("fade", sig.triggers)
        self.assertFalse(sig.counter_trend)                                             # it goes WITH the daily trend
        # the same setup without a bearish daily trend is not a fade
        _, d2 = self.ev(scenario(RALLY + REJECT, tail_vols=REJECT_VOLS), "NEUTRAL")
        self.assertIn("daily trend to be bearish", d2["down"]["fade"])

    # ---- nothing, or vetoes ----------------------------------------------------------------------------------------------
    def test_nothing_in_a_flat_market(self):
        sig, d = self.ev(scenario([96 + 0.05 * math.sin(i / 3) for i in range(N)]), "BEARISH")
        self.assertIsNone(sig)
        self.assertTrue(d["text"])

    def test_a_vertical_move_is_judged_against_the_normal_range_and_not_chased(self):
        """The 1 Dec live case: a long staircase, then one huge bar. The plain 14-bar range is inflated by that bar; the NORMAL range (the bars before the last
        90 minutes) is not, so the move is seen for what it is - far too big to enter late."""
        stair = ramp(96, 96.9, 24, wave=0.10)                                           # a slow climb
        vertical = [(96.9, 98.9, 96.85, 98.8), (98.8, 99.5, 98.6, 99.4), (99.4, 99.9, 99.2, 99.85)]   # then a huge vertical burst
        rows = scenario(stair + vertical)
        f = intraday.compute_features(intraday.candle_frame(rows))
        self.assertLess(f["atr15_base"], f["atr15"] * 0.8)                              # the normal range is well below the inflated one
        sig, d = self.ev(rows, "BEARISH")
        self.assertIsNone(sig)
        self.assertTrue("too late" in d["up"]["breakout"] or "spike" in d["text"], (d["up"]["breakout"], d["text"]))

    def test_never_chases_a_spike(self):
        sig, d = self.ev(scenario([96] * (N - 6) + ramp(96, 99.84, 6)), "NEUTRAL")
        self.assertIsNone(sig)
        self.assertIn("spike", d["text"])

    def test_vetoes_thin_volume_and_open_interest_against(self):
        rows = scenario(BOUNCE)
        sig, d = self.ev(rows, "BEARISH", vol=0.5)
        self.assertIsNone(sig)
        self.assertIn("volume", d["text"])
        sig, d = self.ev(rows, "BEARISH", oi="short_buildup")
        self.assertIsNone(sig)
        self.assertIn("open interest", d["text"])

    def test_a_dead_market_gives_no_call(self):
        quiet = scenario([96 + 0.0004 * i for i in range(N)], wiggle=0.004, morning_wave=0.002)
        sig, d = self.ev(quiet, "BEARISH")
        self.assertIsNone(sig)
        self.assertIn("too quiet", d["text"])

    def test_a_counter_trend_call_must_be_strong_or_confirmed(self):
        old = config.INTRADAY_COUNTER_MIN_TRIGGER
        config.INTRADAY_COUNTER_MIN_TRIGGER = 101                                       # nothing single can be strong enough
        try:
            sig, d = self.ev(scenario(BOUNCE), "BEARISH")
        finally:
            config.INTRADAY_COUNTER_MIN_TRIGGER = old
        self.assertIsNone(sig)
        self.assertIn("against the daily trend", d["text"])

    # ---- the daily trend is a factor, not a gate -------------------------------------------------------------------------
    def test_the_daily_trend_moves_the_score_but_does_not_decide(self):
        rows = scenario(BOUNCE)
        with_trend, _ = self.ev(rows, "BULLISH")
        neutral, _ = self.ev(rows, "NEUTRAL")
        against, _ = self.ev(rows, "BEARISH")
        self.assertIsNotNone(against)                                                   # a strong intraday setup is not blocked by the daily trend
        self.assertGreater(with_trend.score, neutral.score)
        self.assertGreater(neutral.score, against.score)
        self.assertGreaterEqual(with_trend.score - against.score, 8)                    # 15% weight x (90 - 25) points

    def test_little_room_to_the_next_level_cuts_the_score(self):
        rows = scenario(BOUNCE)
        free, _ = self.ev(rows, "BULLISH", room_pct={"up": 3.0, "down": 3.0})
        tight, _ = self.ev(rows, "BULLISH", room_pct={"up": 0.1, "down": 3.0})
        self.assertAlmostEqual(free.score - tight.score, 10, delta=0.2)
        self.assertTrue(tight.stats["low_room"])

    def test_the_live_price_is_used(self):
        rows = scenario(BOUNCE)
        sig, _ = self.ev(rows, "BEARISH", live_price=rows[-1][4] + 0.25)
        self.assertAlmostEqual(sig.stats["last"], rows[-1][4] + 0.25, places=2)

    def test_not_enough_data_means_no_call(self):
        d = {}
        self.assertIsNone(intraday.evaluate("X", scenario(BOUNCE)[:30], diag=d))
        self.assertIn("not enough", d["text"])
        self.assertIsNone(intraday.evaluate("X", None))
        self.assertIsNone(intraday.evaluate("X", [["bad"], [None, 1, 2]]))

    def test_every_feature_behind_a_call_is_recorded(self):
        sig, _ = self.ev(scenario(BOUNCE), "BEARISH")
        for key in ("triggers", "trigger_pts", "alignment", "strength", "volume_pts", "oi_pts", "daily_pts", "daily_bias", "atr15", "atr15_pct",
                    "adx15", "rsi5", "rsi15", "bb_z15", "vwap", "plan_atr"):
            self.assertIn(key, sig.stats, key)
        self.assertEqual(sig.stats["strategy"], "intraday")
        self.assertAlmostEqual(sum(config.INTRADAY_WEIGHTS.values()), 1.0)

    def test_the_scoreboard_shows_how_close_it_was(self):
        import main
        r = ScreenResult(symbol="NATGASMINI", bias="BEARISH", score=52.0, spot=319.0, rsi_value=38.0, volume_ratio=0.9, oi_signal="flat", iv_pct=50.0,
                         trigger_reasons=[], notes="", trend={"ema_gap_pct": -1.8}, parts={"mom": 70.0, "vol": 30.0, "oi": 45.0})
        _, d = self.ev(scenario([96 + 0.05 * math.sin(i / 3) for i in range(N)]), "BEARISH")
        lines = "\n".join(main.scoreboard_lines([r], intraday_notes={"NATGASMINI": d["text"]}))
        self.assertIn("intraday momentum", lines)
        self.assertNotIn("<", lines)


def mirror(rows, centre=100.0):
    """The same market upside-down: every price p becomes 2*centre - p (high and low swap), volumes unchanged."""
    return [[r[0], 2 * centre - r[1], 2 * centre - r[3], 2 * centre - r[2], 2 * centre - r[4], r[5]] for r in rows]


FLIP = {"BULLISH": "BEARISH", "BEARISH": "BULLISH", "NEUTRAL": "NEUTRAL"}


class PutSideTests(unittest.TestCase):
    """Every strategy must work in BOTH directions: the upside-down market must give the upside-down call (same strategies, same score)."""

    CASES = {
        "breakout (counter-trend)": (lambda: scenario(BOUNCE), "BEARISH", 1.2, {}),
        "pullback": (lambda: scenario(PULLBACK, prior=(92, 100), flat_at=100), "BULLISH", 1.2, {}),
        "level break": (lambda: scenario(LEVEL, prior=(96, 100), flat_at=99.6, tail_vols=LEVEL_VOLS), "NEUTRAL", 1.3, {}),
        "vwap reclaim": (lambda: scenario(RECLAIM, prior=(97, 96)), "NEUTRAL", 1.4, {}),
        "exhaustion fade": (lambda: scenario(RALLY + REJECT, tail_vols=REJECT_VOLS), "BEARISH", 1.2, {}),
    }

    def test_each_strategy_has_an_identical_put_or_call_twin(self):
        for name, (make, bias, vol, kw) in self.CASES.items():
            rows = make()
            up = intraday.evaluate("CRUDEOILM", rows, daily_bias=bias, volume_ratio=vol, oi_signal="flat")
            down = intraday.evaluate("CRUDEOILM", mirror(rows), daily_bias=FLIP[bias], volume_ratio=vol, oi_signal="flat")
            self.assertIsNotNone(up, name)
            self.assertIsNotNone(down, f"{name}: the upside-down market gave no call")
            self.assertEqual(down.bias, FLIP[up.bias], name)
            self.assertEqual(sorted(down.triggers), sorted(up.triggers), name)
            self.assertAlmostEqual(down.score, up.score, delta=1.0, msg=name)
            self.assertEqual(down.counter_trend, up.counter_trend, name)

    def test_open_interest_and_room_are_mirrored_too(self):
        rows = scenario(BOUNCE)
        up = intraday.evaluate("CRUDEOILM", rows, "BULLISH", 1.2, "short_covering", room_pct={"up": 0.1, "down": 3.0})
        down = intraday.evaluate("CRUDEOILM", mirror(rows), "BEARISH", 1.2, "long_unwinding", room_pct={"up": 3.0, "down": 0.1})
        self.assertAlmostEqual(up.score, down.score, delta=1.0)
        self.assertTrue(up.stats["low_room"] and down.stats["low_room"])
        # open interest against the PUT (a long build-up) vetoes it, exactly like short build-up vetoes a call
        d = {}
        self.assertIsNone(intraday.evaluate("CRUDEOILM", mirror(rows), "BEARISH", 1.2, "long_buildup", diag=d))
        self.assertIn("open interest", d["text"])

    def test_a_put_call_goes_all_the_way_to_a_put_idea_with_its_own_plan(self):
        rows = mirror(scenario(BOUNCE))
        sig = intraday.evaluate("CRUDEOILM", rows, daily_bias="BULLISH", volume_ratio=1.2, oi_signal="flat")
        self.assertEqual(sig.bias, "BEARISH")
        snap = MockDataProvider(seed=1).get_underlying_snapshot("CRUDEOILM")
        res = ScreenResult(symbol="CRUDEOILM", bias=sig.bias, score=sig.score, spot=snap.spot, rsi_value=sig.rsi5, volume_ratio=1.2, oi_signal="flat",
                           iv_pct=50.0, trigger_reasons=sig.reasons, notes="", trend={}, parts=dict(sig.stats))
        idea = build_trade_idea(snap, res)
        self.assertEqual(idea.option_type, "PE")
        self.assertGreater(idea.target1, idea.entry)                       # a put is bought and sold like any option: premium up is profit
        self.assertLess(idea.stoploss, idea.entry)
        self.assertEqual(idea.context["strategy"] if "strategy" in idea.context else "intraday", "intraday")
        self.assertIn("plan", idea.context)
        self.assertGreater(idea.context["plan"]["delta"], 0.1)             # a put's delta is estimated as a positive number too


class PlanTests(unittest.TestCase):
    def test_plan_is_sized_from_the_range_and_clamped(self):
        p = intraday.plan_percentages(entry=300.0, delta=0.5, atr15=20.0)         # crude-like: a 15-minute range of 20 is small next to a 300 premium
        self.assertEqual(p["t1"], config.INTRADAY_PLAN_T1_MIN_PCT)
        self.assertGreater(p["t2"], p["t1"])
        self.assertGreater(p["t3"], p["t2"])
        self.assertEqual(p["sl"], config.INTRADAY_PLAN_STOP_MIN_PCT)
        big = intraday.plan_percentages(entry=20.0, delta=0.6, atr15=3.0)         # a large range against a small premium: not clamped
        self.assertAlmostEqual(big["t1"], 0.6 * 3.0 / 20.0 * 100, places=1)
        self.assertLessEqual(big["sl"], config.INTRADAY_PLAN_STOP_MAX_PCT)
        # a cheap option with a huge range (the put-side e2e case: premium 9.43, 15-minute range 38) must not get absurd targets
        wild = intraday.plan_percentages(entry=9.43, delta=0.34, atr15=38.0)
        self.assertEqual(wild["t1"], config.INTRADAY_PLAN_T1_MAX_PCT)
        self.assertLessEqual(wild["t2"], max(config.INTRADAY_PLAN_T2_MAX_PCT, wild["t1"] * 1.2))
        self.assertLessEqual(wild["t3"], max(config.INTRADAY_PLAN_T3_MAX_PCT, wild["t2"] * 1.15))
        self.assertTrue(wild["t1"] < wild["t2"] < wild["t3"])
        # a nonsense delta falls back to the default instead of exploding
        self.assertEqual(intraday.plan_percentages(100.0, 0.0, 5.0), intraday.plan_percentages(100.0, config.INTRADAY_DEFAULT_DELTA, 5.0))

    def test_an_intraday_call_gets_the_sized_plan_and_a_daily_call_keeps_the_fixed_one(self):
        snap = MockDataProvider(seed=1).get_underlying_snapshot("CRUDEOILM")
        parts_i = {"strategy": "intraday", "plan_atr": {"atr15": 12.0}, "triggers": ["breakout"], "counter_trend": False}
        mk = lambda parts: ScreenResult(symbol="CRUDEOILM", bias="BULLISH", score=80.0, spot=snap.spot, rsi_value=60.0, volume_ratio=1.2, oi_signal="flat",
                                        iv_pct=50.0, trigger_reasons=["r"], notes="", trend={}, parts=parts)
        i = build_trade_idea(snap, mk(parts_i))
        plan = i.context["plan"]
        self.assertAlmostEqual(i.target1, round(i.entry * (1 + plan["t1"] / 100), 2), places=2)
        self.assertAlmostEqual(i.stoploss, round(i.entry * (1 - plan["sl"] / 100), 2), places=2)
        self.assertLess(plan["t1"], config.TARGET_PCT_T1)                           # smaller steps than the daily-trend plan
        d = build_trade_idea(snap, mk({"mom": 70.0}))
        self.assertNotIn("plan", d.context)
        self.assertAlmostEqual(d.target1, round(d.entry * (1 + config.TARGET_PCT_T1 / 100), 2), places=2)


class TimeStopTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._cwd = os.getcwd()
        os.chdir(self.tmp)
        self.addCleanup(os.chdir, self._cwd)
        self.far = (dt.date.today() + dt.timedelta(days=20)).strftime("%d%b%Y").upper()
        for k in ("INTRADAY_TIME_STOP_MIN", "INTRADAY_TIME_STOP_MAX"):         # a fixed 75-minute window: these tests are about the stop itself
            self.addCleanup(setattr, config, k, getattr(config, k))
            setattr(config, k, config.INTRADAY_TIME_STOP_MINUTES)

    def idea(self, strategy):
        ctx = {"is_index": True}
        if strategy:
            ctx["strategy"] = strategy
        return TradeIdea(symbol="CRUDEOILM", option_type="CE", strike=7750.0, expiry=self.far, bias="BULLISH", entry=100.0, target1=106.0, target2=110.0,
                         target3=115.0, stoploss=90.0, score=75.0, rationale="t", reasons=["r"], lot_size=10, n_targets=3, context=ctx)

    def open(self, strategy, minutes_ago):
        a = PaperTradingAccount(log_file=os.path.join(self.tmp, "p.csv"))
        pos = a.open_trade(self.idea(strategy))
        pos.opened_at = (dt.datetime.now() - dt.timedelta(minutes=minutes_ago)).isoformat(timespec="seconds")
        return a, pos

    def test_intraday_call_without_target_1_is_closed_after_the_limit(self):
        a, pos = self.open("intraday_momentum", config.INTRADAY_TIME_STOP_MINUTES + 5)
        a.mark_to_market("CRUDEOILM", "CE", 7750.0, 101.0)
        self.assertEqual((pos.status, pos.fills[-1].level), ("CLOSED", "TSTOP"))

    def test_not_before_the_limit_not_after_target_1_and_not_for_daily_calls(self):
        a, early = self.open("intraday_momentum", 20)
        a.mark_to_market("CRUDEOILM", "CE", 7750.0, 101.0)
        self.assertEqual(early.status, "OPEN")
        a2, hit = self.open("intraday_momentum", config.INTRADAY_TIME_STOP_MINUTES + 30)
        a2.mark_to_market("CRUDEOILM", "CE", 7750.0, 107.0)                       # reaches Target 1 first (and books a lot)
        self.assertEqual(hit.status, "PARTIAL")
        a2.mark_to_market("CRUDEOILM", "CE", 7750.0, 104.0)                       # long past the limit but T1 is done: no time stop
        self.assertNotEqual(hit.fills[-1].level, "TSTOP")
        a3, daily = self.open(None, config.INTRADAY_TIME_STOP_MINUTES + 30)
        a3.mark_to_market("CRUDEOILM", "CE", 7750.0, 101.0)
        self.assertEqual(daily.status, "OPEN")


if __name__ == "__main__":
    unittest.main()
