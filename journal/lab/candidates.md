# Rule lab - candidates (cumulative)

## Candidate rules (the live rules do not change until the weekly meeting approves one)

Only out-of-sample days (after the candidate was proposed, clean data, live volume) count as evidence.

### rsi_cap_65 - momentum earns no extra credit for RSI above 65 (calls) / below 35 (puts) (proposed 2026-11-26)
- In-sample (shaped by these days, do not trust): live 0 alerts, 0 wins, 0 reached T1, ₹0; with the rule 0 alerts, 0 wins, 0 reached T1, ₹0.
- **Out-of-sample:** live 10 alerts, 6 wins, 6 reached T1, +₹27,982; with the rule 9 alerts, 5 wins, 5 reached T1, +₹20,661.
- Trade-off out-of-sample: drops 1 winner(s), avoids 1 loser(s), adds 0 winner(s) and 1 loser(s).
- Verdict: **too early** (10 out-of-sample alerts; need about 30).

### stretched_penalty_5 - stretched-trend penalty: -5 points when a call is bought with RSI 70+ (or a put with RSI 30-); the live rules apply none (proposed 2026-11-26)
- In-sample (shaped by these days, do not trust): live 0 alerts, 0 wins, 0 reached T1, ₹0; with the rule 0 alerts, 0 wins, 0 reached T1, ₹0.
- **Out-of-sample:** live 10 alerts, 6 wins, 6 reached T1, +₹27,982; with the rule 9 alerts, 6 wins, 6 reached T1, +₹39,494.
- Trade-off out-of-sample: drops 0 winner(s), avoids 1 loser(s), adds 0 winner(s) and 0 loser(s).
- Verdict: **too early** (10 out-of-sample alerts; need about 30).

### continuation_bonus_6 - continuation profile bonus: +6 for a 2%+ move in the trade's direction with agreeing OI and a trend not stretched; the live rules apply none (proposed 2026-11-26)
- In-sample (shaped by these days, do not trust): live 0 alerts, 0 wins, 0 reached T1, ₹0; with the rule 0 alerts, 0 wins, 0 reached T1, ₹0.
- **Out-of-sample:** live 10 alerts, 6 wins, 6 reached T1, +₹27,982; with the rule 13 alerts, 9 wins, 9 reached T1, +₹41,249.
- Trade-off out-of-sample: drops 0 winner(s), avoids 0 loser(s), adds 3 winner(s) and 0 loser(s).
- Verdict: **too early** (13 out-of-sample alerts; need about 30).

### oi_must_agree - no alert unless open interest agrees with the trade (stocks) (proposed 2026-11-26)
- In-sample (shaped by these days, do not trust): live 0 alerts, 0 wins, 0 reached T1, ₹0; with the rule 0 alerts, 0 wins, 0 reached T1, ₹0.
- **Out-of-sample:** live 10 alerts, 6 wins, 6 reached T1, +₹27,982; with the rule 10 alerts, 5 wins, 5 reached T1, +₹9,148.
- Trade-off out-of-sample: drops 1 winner(s), avoids 0 loser(s), adds 0 winner(s) and 1 loser(s).
- Verdict: **too early** (10 out-of-sample alerts; need about 30).

### move_1pct_with_trade - no alert unless the commodity is already 1%+ in the trade's direction today (proposed 2026-11-26)
- In-sample (shaped by these days, do not trust): live 0 alerts, 0 wins, 0 reached T1, ₹0; with the rule 0 alerts, 0 wins, 0 reached T1, ₹0.
- **Out-of-sample:** live 10 alerts, 6 wins, 6 reached T1, +₹27,982; with the rule 8 alerts, 5 wins, 5 reached T1, +₹21,450.
- Trade-off out-of-sample: drops 1 winner(s), avoids 2 loser(s), adds 0 winner(s) and 1 loser(s).
- Verdict: **too early** (10 out-of-sample alerts; need about 30).

### volume_credit_only_if_move_agrees - volume only earns its points when today's move agrees with the trade (high volume on a rally is no support for a put) (proposed 2026-11-27)
- In-sample (shaped by these days, do not trust): live 0 alerts, 0 wins, 0 reached T1, ₹0; with the rule 0 alerts, 0 wins, 0 reached T1, ₹0.
- **Out-of-sample:** live 10 alerts, 6 wins, 6 reached T1, +₹27,982; with the rule 10 alerts, 6 wins, 6 reached T1, +₹27,982.
- Trade-off out-of-sample: drops 0 winner(s), avoids 0 loser(s), adds 0 winner(s) and 0 loser(s).
- Verdict: **too early** (10 out-of-sample alerts; need about 30).

### daily_price_vs_ema9 - no stock alert unless the stock's price is on the right side of its DAILY EMA9 (above for a call, below for a put); rows without the data pass (proposed 2026-11-27)
- In-sample (shaped by these days, do not trust): live 0 alerts, 0 wins, 0 reached T1, ₹0; with the rule 0 alerts, 0 wins, 0 reached T1, ₹0.
- **Out-of-sample:** live 10 alerts, 6 wins, 6 reached T1, +₹27,982; with the rule 9 alerts, 6 wins, 6 reached T1, +₹28,090.
- Trade-off out-of-sample: drops 0 winner(s), avoids 1 loser(s), adds 0 winner(s) and 0 loser(s).
- Verdict: **too early** (10 out-of-sample alerts; need about 30).

### daily_ema_gap_1pct - no stock alert unless the DAILY EMA9/EMA20 gap is at least 1% in the trade's direction (a real trend, not a thin one); rows without the data pass (proposed 2026-11-27)
- In-sample (shaped by these days, do not trust): live 0 alerts, 0 wins, 0 reached T1, ₹0; with the rule 0 alerts, 0 wins, 0 reached T1, ₹0.
- **Out-of-sample:** live 10 alerts, 6 wins, 6 reached T1, +₹27,982; with the rule 9 alerts, 6 wins, 6 reached T1, +₹28,206.
- Trade-off out-of-sample: drops 0 winner(s), avoids 1 loser(s), adds 0 winner(s) and 0 loser(s).
- Verdict: **too early** (10 out-of-sample alerts; need about 30).

### continuation_late_day - a continuation bonus (+8) counts only once the session's direction is established (entry 2 hours or more after the commodity day starts); the live rules apply none (proposed 2026-11-27)
- In-sample (shaped by these days, do not trust): live 0 alerts, 0 wins, 0 reached T1, ₹0; with the rule 0 alerts, 0 wins, 0 reached T1, ₹0.
- **Out-of-sample:** live 10 alerts, 6 wins, 6 reached T1, +₹27,982; with the rule 13 alerts, 9 wins, 9 reached T1, +₹41,249.
- Trade-off out-of-sample: drops 0 winner(s), avoids 0 loser(s), adds 3 winner(s) and 0 loser(s).
- Verdict: **too early** (13 out-of-sample alerts; need about 30).

### room_to_level_1pct - no alert unless there is at least 1% of room to the next support (put) / resistance (call) - the next level from the 20-day high/low, previous day high/low, pivots and round numbers; rows without levels pass (proposed 2026-11-27)
- In-sample (shaped by these days, do not trust): live 0 alerts, 0 wins, 0 reached T1, ₹0; with the rule 0 alerts, 0 wins, 0 reached T1, ₹0.
- **Out-of-sample:** live 10 alerts, 6 wins, 6 reached T1, +₹27,982; with the rule 1 alerts, 0 wins, 0 reached T1, -₹9,531.
- Trade-off out-of-sample: drops 6 winner(s), avoids 4 loser(s), adds 0 winner(s) and 1 loser(s).
- Verdict: **too early** (10 out-of-sample alerts; need about 30).

### alert_score_73 - raise the alert score from 70 to 73 (the 70-72.9 band went 0 for 4 on 26-27 Nov) (proposed 2026-11-27)
- In-sample (shaped by these days, do not trust): live 0 alerts, 0 wins, 0 reached T1, ₹0; with the rule 0 alerts, 0 wins, 0 reached T1, ₹0.
- **Out-of-sample:** live 10 alerts, 6 wins, 6 reached T1, +₹27,982; with the rule 6 alerts, 4 wins, 4 reached T1, +₹16,334.
- Trade-off out-of-sample: drops 2 winner(s), avoids 3 loser(s), adds 0 winner(s) and 1 loser(s).
- Verdict: **too early** (10 out-of-sample alerts; need about 30).

### momentum_part_min_60 - no alert unless the momentum part of the score is at least 60 (a thin daily trend cannot be carried over the line by volume alone); rows without score parts pass (proposed 2026-11-27)
- In-sample (shaped by these days, do not trust): live 0 alerts, 0 wins, 0 reached T1, ₹0; with the rule 0 alerts, 0 wins, 0 reached T1, ₹0.
- **Out-of-sample:** live 10 alerts, 6 wins, 6 reached T1, +₹27,982; with the rule 8 alerts, 6 wins, 6 reached T1, +₹28,314.
- Trade-off out-of-sample: drops 0 winner(s), avoids 2 loser(s), adds 0 winner(s) and 0 loser(s).
- Verdict: **too early** (10 out-of-sample alerts; need about 30).

### min_premium_10 - no alert when the option premium is under Rs 10 (tiny premiums have big relative spreads and a stop worth only a few ticks) (proposed 2026-11-27)
- In-sample (shaped by these days, do not trust): live 0 alerts, 0 wins, 0 reached T1, ₹0; with the rule 0 alerts, 0 wins, 0 reached T1, ₹0.
- **Out-of-sample:** live 10 alerts, 6 wins, 6 reached T1, +₹27,982; with the rule 10 alerts, 6 wins, 6 reached T1, +₹27,982.
- Trade-off out-of-sample: drops 0 winner(s), avoids 0 loser(s), adds 0 winner(s) and 0 loser(s).
- Verdict: **too early** (10 out-of-sample alerts; need about 30).

### intraday_15m_must_agree - no alert unless the stock's 15-minute EMA9 vs EMA20 agrees with the trade (rows without intraday data pass) (proposed 2026-11-27)
- In-sample (shaped by these days, do not trust): live 0 alerts, 0 wins, 0 reached T1, ₹0; with the rule 0 alerts, 0 wins, 0 reached T1, ₹0.
- **Out-of-sample:** live 10 alerts, 6 wins, 6 reached T1, +₹27,982; with the rule 10 alerts, 6 wins, 6 reached T1, +₹27,982.
- Trade-off out-of-sample: drops 0 winner(s), avoids 0 loser(s), adds 0 winner(s) and 0 loser(s).
- Verdict: **too early** (10 out-of-sample alerts; need about 30).

### window_skip_edges - alerts only from 30 minutes after the commodity day starts until 30 minutes before the day's last-alert time (skip the opening half hour and the last stretch) (proposed 2026-11-30)
- In-sample (shaped by these days, do not trust): live 0 alerts, 0 wins, 0 reached T1, ₹0; with the rule 0 alerts, 0 wins, 0 reached T1, ₹0.
- **Out-of-sample:** live 10 alerts, 6 wins, 6 reached T1, +₹27,982; with the rule 8 alerts, 3 wins, 3 reached T1, +₹450.
- Trade-off out-of-sample: drops 3 winner(s), avoids 3 loser(s), adds 0 winner(s) and 4 loser(s).
- Verdict: **too early** (10 out-of-sample alerts; need about 30).
