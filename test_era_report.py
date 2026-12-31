import era_report


def row(date, clock, pnl, t1, score=70, symbol="CRUDEOILM", strike=7500, alerted=True):
    return {"date": date, "entry_clock": clock, "symbol": symbol, "option_type": "CE", "strike": strike, "score": score, "alerted": alerted,
            "a_capital": 10000.0, "a_pnl": pnl, "b_capital": 3000.0, "b_pnl": pnl / 3, "t1_reached": t1}


def test_twin_alert_counted_once_and_periods():
    rows = [row("2026-12-28", "15:35", 500, True, 78), row("2026-12-28", "15:35", 490, True, 70),   # same contract, same minute: one trade
            row("2026-12-29", "16:00", -200, False, strike=7600), row("2026-12-29", "17:00", 100, True, alerted=False),
            row("2026-12-24", "16:00", -900, False)]                                                 # before the package: only in all-history
    text = "\n".join(era_report.package_lines(rows, "2026-12-29"))
    assert "Package era from Mon 28 Dec 2026" in text
    assert "Package      +₹300" in text and "50% (1/2)" in text            # 500 - 200, two trades, one reached T1
    assert "Today        -₹200" in text
    assert "success 33% (1/3)" in text                                     # all history incl. 24 Dec


def test_nothing_before_the_era():
    assert era_report.package_lines([row("2026-12-24", "16:00", 1, True)], "2026-12-24") == []
