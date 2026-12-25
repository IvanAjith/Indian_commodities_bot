"""Tests for the breakout-with-room rule (quality.py) and its live gate."""
import config
import livegates
import quality

I = {"last": 7510.0, "prev_high": 7500.0, "prev_low": 7400.0}
UP = {"levels": {"room_up_pct": 0.5, "room_down_pct": 1.0}}


def test_call_passes_when_beyond_yesterdays_high_with_room_before_cutoff():
    ev = quality.evaluate(True, I, UP, "17:00")
    assert ev["known"] and ev["passes"] and ev["fails"] == []
    assert ev["room_pct"] == 0.5 and ev["beyond_pct"] > 0


def test_put_needs_price_below_yesterdays_low():
    i = {"last": 7390.0, "prev_high": 7500.0, "prev_low": 7400.0}
    assert quality.evaluate(False, i, UP, "17:00")["passes"]
    assert "beyond" in quality.evaluate(False, I, UP, "17:00")["fails"]          # price is above yesterday's low


def test_room_beyond_and_time_each_fail_separately():
    assert quality.evaluate(True, I, {"levels": {"room_up_pct": 0.35}}, "17:00")["fails"] == ["room"]
    assert quality.evaluate(True, {"last": 7490.0, "prev_high": 7500.0}, UP, "17:00")["fails"] == ["beyond"]
    assert quality.evaluate(True, I, UP, "19:00")["fails"] == ["time"]
    assert quality.evaluate(True, I, UP, "18:59")["passes"]


def test_loose_room_variant_is_recorded_separately():
    ev = quality.evaluate(True, I, {"levels": {"room_up_pct": 0.35}}, "17:00")
    assert not ev["passes"] and ev["passes_loose"]


def test_missing_picture_is_unknown_and_never_passes_or_raises():
    for args in ((True, {}, UP, "17:00"), (True, I, {}, "17:00"), (True, None, None, None), (True, {"last": 1.0}, UP, "17:00")):
        ev = quality.evaluate(*args)
        assert ev["known"] is False and ev["passes"] is False


def test_row_q_rescored_from_a_journal_row():
    row = {"option_type": "CE", "intraday": I, "trend_daily": UP, "entry_clock": "16:10"}
    assert quality.row_q(row) is True
    assert quality.row_q(dict(row, entry_clock="19:30")) is False
    assert quality.row_q({"option_type": "CE"}) is None


def _ctx(q):
    return {"score_parts": {"quality": q}}


def test_live_gate_blocks_a_failed_rule_but_not_an_unknown_one(monkeypatch):
    monkeypatch.setattr(config, "QUALITY_GATE_LIVE", True)
    fail = quality.evaluate(True, I, {"levels": {"room_up_pct": 0.2}}, "17:00")
    assert "quality_gate" in livegates.blocks(_ctx(fail), "CRUDEOILM", "daily_trend", "17:00")
    ok = quality.evaluate(True, I, UP, "17:00")
    assert "quality_gate" not in livegates.blocks(_ctx(ok), "CRUDEOILM", "daily_trend", "17:00")
    unknown = quality.evaluate(True, {}, {}, "17:00")
    assert "quality_gate" not in livegates.blocks(_ctx(unknown), "CRUDEOILM", "daily_trend", "17:00")
    assert livegates.blocks({"score_parts": {}}, "CRUDEOILM", "daily_trend", "17:00") == []     # an old row with no tag is never blocked


def test_time_failure_alone_is_left_to_the_time_gate(monkeypatch):
    monkeypatch.setattr(config, "QUALITY_GATE_LIVE", True)
    late = quality.evaluate(True, I, UP, "19:30")
    codes = livegates.blocks(_ctx(late), "CRUDEOILM", "daily_trend", "19:30")
    assert "time_gate" in codes and "quality_gate" not in codes


def test_switch_off_reverts_the_gate(monkeypatch):
    monkeypatch.setattr(config, "QUALITY_GATE_LIVE", False)
    fail = quality.evaluate(True, I, {"levels": {"room_up_pct": 0.2}}, "17:00")
    assert "quality_gate" not in livegates.blocks(_ctx(fail), "CRUDEOILM", "daily_trend", "17:00")


def test_live_files_do_not_import_the_report():
    for name in ("quality.py", "livegates.py"):
        assert "candidate_report" not in open(name).read()
