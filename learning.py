"""
learning.py
-----------
DAILY LEARNING: what today's journal rows teach about the quality of the calls. Sent right after each session summary, and kept for the Friday review.

It answers four questions, from the measured facts of today's closed trades (journal/trades.jsonl rows):
  1. What did we learn today?
  2. Which SILENT calls (never alerted) reached targets, and why were they silent / why did they work?
  3. Which ALERTED calls did not reach their targets, and why?
  4. What would we tune? Each recommendation says how many trades it rests on. NOTHING is changed by itself: the recommendations are also appended to
     journal/lab/recommendations.jsonl, and the Friday weekly review counts how often each came back before anyone decides.

Pure functions over rows (dicts): no API calls.
"""

import json
import os
import datetime as dt

import config
import journal

LEVEL_ORDER = ["T1", "T2", "T3"]


def _best_level(r):
    hit = [lv for lv in LEVEL_ORDER if lv in (r.get("levels_hit") or [])]
    if hit:
        return hit[-1]
    return "T1" if r.get("t1_reached") else ""


def _name(r):
    return f"{r['symbol']} {r['strike']:g} {r['option_type']} ({r.get('entry_clock', '?')})"


def _threshold(r):
    return config.INTRADAY_ALERT_SCORE if r.get("strategy") == "intraday" else config.ALERT_SCORE


def _last_alert_time():
    try:
        return config.day_last_cutoff()
    except Exception:
        return None


def silent_reason(r) -> str:
    """Why a trade stayed silent (no Telegram alert)."""
    sc = r.get("score") or 0.0
    last = _last_alert_time()
    if r.get("variant") == "index_regime":
        return "it is a regime test: tracked silently by design, never alerted"
    if r.get("live_block"):
        try:
            import livegates
            return "a live gate stopped the alert: " + "; ".join(livegates.TEXT.get(c, c) for c in r["live_block"])
        except Exception:
            return "a live gate stopped the alert"
    if sc < _threshold(r):
        try:
            import confirm
            v2 = confirm.row_v2(r)
        except Exception:
            v2 = None
        extra = (f" - with the confirmation bonus ({v2[1]} of 5 intraday confirmations) it would have scored {v2[0]:.0f}"
                 if v2 and v2[0] >= _threshold(r) else "")
        return f"its score {sc:.0f} was under the alert score {_threshold(r):.0f}{extra}"
    if last and (r.get("entry_clock") or "") > last:
        return f"it came after the last new-alert time ({last})"
    return "a gate blocked it (budget, liquidity, one open call per commodity or the repeat rules)"


def _risk_text(code):
    return journal.RISK_FACTORS.get(code, (code, ""))[0]


def _good_text(code):
    return journal.GOOD_FACTORS.get(code, code)


def _why_not_target(r) -> str:
    out = r.get("outcome")
    peak = r.get("peak_gain_pct") or 0.0
    if out == "STOP_BEFORE_T1":
        why = "the stoploss was hit first" + (f" after peaking at only {peak:+.1f}%" if peak else "")
    elif out == "COST_STOP":
        why = f"Target 1 was taken, then the rest fell back to cost (peak {peak:+.1f}%)"
    elif out == "TRAIL_STOP":
        why = f"Targets 1 and 2 were taken, then the trailing stop closed the last lot (peak {peak:+.1f}%)"
    elif r.get("exit_level") == "TSTOP":
        why = f"no follow-through: closed by the time stop after {r.get('minutes_open') or 0:.0f} min (peak {peak:+.1f}%)"
    elif r.get("exit_level") == "MOMEXIT":
        why = "the trade watch saw the momentum die and closed it"
    elif out == "SQUARE_OFF":
        why = "neither stop nor targets came in time; closed at the square-off"
    else:
        why = r.get("outcome_label") or "ended early"
    risks = [_risk_text(c) for c in (r.get("risk_codes") or [])]
    if (r.get("score_parts") or {}).get("counter_trend"):
        risks.append("it was against the daily trend")
    if risks:
        why += "; warning signs at entry: " + ", ".join(dict.fromkeys(risks))
    return why


def _why_worked(r) -> str:
    sp = r.get("score_parts") or {}
    bits = []
    if r.get("score") is not None:
        bits.append(f"score {r['score']:.0f}")
    if sp.get("triggers"):
        bits.append("trigger: " + ", ".join(journal_label(t) for t in sp["triggers"]))
    goods = [_good_text(c) for c in (r.get("good_codes") or []) if c != "high_score"]
    if goods:
        bits.append("; ".join(goods))
    risks = [_risk_text(c) for c in (r.get("risk_codes") or [])]
    if risks:
        bits.append("it worked despite: " + ", ".join(risks))
    return "; ".join(bits)


def journal_label(t):
    try:
        import intraday
        return intraday.LABELS.get(t, t)
    except Exception:
        return t


def _gate_blocked(r) -> list:
    """The live gates (livegates.py) that this row would break - used so a tuning idea never counts calls the gates stop on purpose."""
    try:
        import livegates
        return livegates.blocks({"score_parts": r.get("score_parts")}, r.get("symbol", ""), r.get("strategy", ""), r.get("entry_clock") or "00:00")
    except Exception:
        return []


def _minutes(clock):
    try:
        h, m = str(clock).split(":")[:2]
        return int(h) * 60 + int(m)
    except Exception:
        return None


def tidy_silent(rows):
    """Silent rows without double counting, WITHOUT hiding trades:
      * the same strike logged twice for the same signal (a regime test and a score test in the same minute) counts once - the real score test is kept;
        separate trades on one strike at different times (e.g. 15:35, 18:47 and 19:52) all stay;
      * a full-size row (CRUDEOIL, NATURALGAS) whose mini twin was logged within 5 minutes is the same call at 10x the size: left out;
        a full-size row with no mini twin stays, scaled to the mini's size so the rupees are comparable (config.LIVE_FULLSIZE_SCALE).
    Returns (rows, twins_left_out, duplicates_merged)."""
    twins_map = getattr(config, "LIVE_FULLSIZE_TWINS", {})
    scale = getattr(config, "LIVE_FULLSIZE_SCALE", {})

    def has_mini(r):
        mini = twins_map.get(r.get("symbol"))
        return any(o.get("symbol") == mini and o.get("date") == r.get("date") and o.get("option_type") == r.get("option_type") and o.get("strike") == r.get("strike")
                   and abs((_minutes(o.get("entry_clock")) or 0) - (_minutes(r.get("entry_clock")) or 0)) <= 5 for o in rows)

    kept, n_twins = [], 0
    for r in rows:
        if r.get("symbol") in twins_map:
            if has_mini(r):
                n_twins += 1
                continue
            r = dict(r, a_pnl=round((r.get("a_pnl") or 0.0) * scale.get(r["symbol"], 1.0), 2), scaled_from_full_size=True)
        kept.append(r)
    out, dups = [], 0
    for r in sorted(kept, key=lambda r: (r.get("date") or "", r.get("symbol") or "", r.get("option_type") or "", r.get("strike") or 0, _minutes(r.get("entry_clock")) or 0)):
        last = out[-1] if out else None
        same = (last and (last.get("date"), last.get("symbol"), last.get("option_type"), last.get("strike")) == (r.get("date"), r.get("symbol"), r.get("option_type"), r.get("strike"))
                and abs((_minutes(last.get("entry_clock")) or 0) - (_minutes(r.get("entry_clock")) or 0)) <= 2)
        if same:
            dups += 1
            if last.get("variant") == "index_regime" and r.get("variant") != "index_regime":
                out[-1] = r                       # keep the real score test, not the regime test logged in the same minute
            continue
        out.append(r)
    return sorted(out, key=lambda r: (r.get("date") or "", _minutes(r.get("entry_clock")) or 0)), n_twins, dups


def _stats(rows):
    return {"n": len(rows), "t1": sum(1 for r in rows if r.get("t1_reached")), "all": sum(1 for r in rows if r.get("outcome") == "ALL_TARGETS"),
            "pnl": round(sum(r.get("a_pnl") or 0.0 for r in rows), 2)}


def _money(x):
    return f"{'+' if x >= 0 else '-'}₹{abs(x):,.0f}"


def recommendations(rows, follow=None) -> list:
    """[(code, text, evidence_n)] - what these rows suggest tuning. Small samples are labelled as such by the caller."""
    recs = []
    alerted = [r for r in rows if r.get("alerted")]
    silent_all, _tw, _dup = tidy_silent([r for r in rows if not r.get("alerted")])
    silent = [r for r in silent_all if r.get("variant") != "index_regime"]
    last = _last_alert_time()

    # an idea only counts calls an alert could really have been sent for: not the ones the live gates stop on purpose
    near = [r for r in silent if _threshold(r) - 10 <= (r.get("score") or 0) < _threshold(r) and not _gate_blocked(r)]
    w = sum(1 for r in near if r.get("t1_reached"))
    if len(near) >= 3 and w >= 2 and w > len(near) - w and sum(r.get("a_pnl") or 0 for r in near) > 0:
        recs.append(("LOWER_ALERT_SCORE", f"Silent calls scoring just under the alert score did well ({w} of {len(near)} reached Target 1): consider lowering "
                     f"the alert score by about 5 points, and check on the week's data that the extra calls also win.", len(near)))

    late = [r for r in silent if last and (r.get("entry_clock") or "") > last and (r.get("score") or 0) >= _threshold(r)]
    lw = sum(1 for r in late if r.get("t1_reached"))
    if lw >= 2 and lw > len(late) - lw and not getattr(config, "LIVE_GATE_TIME", False):      # (with the 19:00 gate on, a later cut-off is a Friday decision)
        recs.append(("LATER_CUTOFF", f"Calls after the last-alert time ({last}) kept working ({lw} of {len(late)} reached Target 1): consider allowing "
                     f"new alerts a little later.", len(late)))

    flat = [r for r in alerted if r.get("exit_level") == "TSTOP" and (r.get("peak_gain_pct") or 0) < 4]
    if flat:
        recs.append(("SHORTER_TIME_STOP", f"{len(flat)} alerted call(s) never moved and waited out the whole time stop: check in the early-exit follow-up whether a "
                     f"shorter window or a stricter entry on trades with weak follow-through would have been better.", len(flat)))

    nonwin = [r for r in alerted if not r.get("t1_reached")]
    win = [r for r in alerted if r.get("t1_reached")]
    codes = {}
    for r in nonwin:
        for c in set(r.get("risk_codes") or []):
            codes[c] = codes.get(c, 0) + 1
    for c, k in sorted(codes.items(), key=lambda kv: -kv[1]):
        if c in journal.RISK_FACTORS and not any(c in (r.get("risk_codes") or []) for r in win):
            recs.append((f"RISK_{c.upper()}", f"'{_risk_text(c)}' was present in {k} alerted call(s) that missed Target 1 and in none of the winners: "
                         f"{journal.RISK_FACTORS[c][1]}", k))
            break

    reg = [r for r in tidy_silent([r for r in rows if r.get("variant") == "index_regime" and not r.get("alerted")])[0] if not _gate_blocked(r)]
    sr = _stats(reg)
    first_alert = min((r.get("entry_clock") or "99:99" for r in alerted), default=None)
    if sr["n"] >= 3 and sr["t1"] >= 2 and sr["pnl"] > 0 and (not alerted or sr["t1"] / sr["n"] > _stats(alerted)["t1"] / max(len(alerted), 1)):
        early = [r for r in reg if r.get("t1_reached") and first_alert and (r.get("entry_clock") or "") < first_alert]
        recs.append(("REGIME_TO_ALERT", f"The silent regime-test calls reached Target 1 in {sr['t1']} of {sr['n']} ({_money(sr['pnl'])})"
                     + (f", and {len(early)} of them entered before the first alert ({first_alert})" if early else "")
                     + ": consider turning the regime signal into a real alert for the two intraday names, behind the same quality checks "
                       "(they see a trend day earlier than the intraday triggers do).", sr["n"]))
    silent = [r for r in silent if not _gate_blocked(r)]
    sa, ss = _stats(alerted), _stats(silent)
    if sa["n"] >= 3 and ss["n"] >= 3 and ss["t1"] / ss["n"] > sa["t1"] / sa["n"] + 0.25:
        recs.append(("FILTERS_TOO_STRICT", f"Silent calls reached Target 1 more often ({ss['t1']} of {ss['n']}) than alerted ones ({sa['t1']} of {sa['n']}): "
                     f"the alert filters may be rejecting good calls - look at which gate blocked them.", ss["n"]))
    if sa["n"] >= 3 and sa["t1"] / sa["n"] <= 0.34:
        recs.append(("FILTERS_TOO_LOOSE", f"Only {sa['t1']} of {sa['n']} alerted calls reached Target 1: raise the alert score or add a veto.", sa["n"]))
    paid = [d for d in (follow or []) if d.get("levels_after") and "SL" not in d["levels_after"]]
    if paid:
        recs.append(("EARLY_EXIT_COST", f"{len(paid)} of {len(follow)} early exit(s) went on to reach a target: consider a longer time stop, a stricter momentum-exit "
                     f"rule or (for stops at cost after Target 1) a looser stop after Target 1; see the weekly count.", len(follow)))
    return recs


def follow_rows(journal_dir: str, day: str) -> list:
    """What the day's early exits (time stop / momentum exit) did afterwards (journal/follow.jsonl; the last line per trade wins)."""
    path = os.path.join(journal_dir, "follow.jsonl")
    if not os.path.exists(path):
        return []
    last = {}
    with open(path, encoding="utf-8") as fh:
        for x in fh:
            if x.strip():
                d = json.loads(x)
                if d.get("date") == day:
                    last[(d["symbol"], d["strike"], d["option_type"], d["opened_at"])] = d
    return list(last.values())


def _follow_line(d) -> str:
    name = f"{d['symbol']} {d['strike']:g} {d['option_type']}"
    lv = d.get("levels_after") or []
    how = {"TSTOP": "time stop", "MOMEXIT": "momentum exit"}.get(d["exit_level"], "stop back at cost after Target 1")
    if d.get("kind") == "cost_stop":
        if "SL" in lv or not lv:
            return f"{name}: stopped at cost after Target 1 ({d['exit_clock']}); the rest then did not reach T2/T3 - the cost stop lost nothing."
        return (f"{name}: stopped at cost after Target 1 ({d['exit_clock']}); it then reached {', '.join(lv)} (peak ₹{d['peak_after']:.2f}) before "
                f"a {config.POST_T1_LOOSE_STOP_PCT:g}% drop under entry - a looser stop would have paid.")
    if "SL" in lv:
        return f"{name}: closed by the {how} at {d['exit_clock']}; it then hit its stop - the exit saved money."
    if lv:
        return (f"{name}: closed by the {how} at {d['exit_clock']} (₹{d['exit_price']:.2f}); it then reached {', '.join(lv)} "
                f"(peak ₹{d['peak_after']:.2f}, {d['peak_gain_after_pct']:+.0f}% from entry) - holding would have paid.")
    return (f"{name}: closed by the {how} at {d['exit_clock']}; it then went nowhere "
            f"(peak {d['peak_gain_after_pct']:+.0f}% from entry) - the exit was right.")


def daily_report(rows, day: str, final: bool = True, follow=None) -> str:
    """The Telegram text (HTML). rows: all journal rows (any date)."""
    today = [r for r in rows if r.get("date") == day]
    title = f"\U0001F9E0 <b>What today taught us - {day}</b>"
    if not today:
        return title + "\nNo closed trades yet, so nothing to learn from."
    alerted = [r for r in today if r.get("alerted")]
    silent, n_twins, n_dups = tidy_silent([r for r in today if not r.get("alerted")])
    sa, ss = _stats(alerted), _stats(silent)
    lines = [title,
             f"Alerted calls: {sa['n']} - {sa['t1']} reached Target 1, {sa['all']} hit all targets, {_money(sa['pnl'])}.",
             f"Silent calls: {ss['n']} - {ss['t1']} reached Target 1, {ss['all']} hit all targets, {_money(ss['pnl'])} (learning only)."]
    if n_twins or n_dups:
        lines.append(f"<i>Each strike is counted once"
                     + (f" ({n_dups} duplicate row{'s' if n_dups != 1 else ''} merged)" if n_dups else "")
                     + (f"; {n_twins} full-size twin row{'s' if n_twins != 1 else ''} left out - the same calls as the mini at 10x the size" if n_twins else "")
                     + (f"; {sum(1 for r in silent if r.get('scaled_from_full_size'))} full-size call(s) with no mini twin shown at mini size"
                        if any(r.get('scaled_from_full_size') for r in silent) else "") + ".</i>")

    sw = [r for r in silent if r.get("t1_reached")]
    lines.append(f"\n\U0001F507 <b>Silent calls that reached targets: {len(sw)} of {len(silent)}</b>")
    if not sw:
        lines.append("  none")
    for r in sw:
        goods = [_good_text(c) for c in (r.get("good_codes") or [])]
        lines.append(f"  • {_name(r)} reached {_best_level(r)} ({_money(r.get('a_pnl') or 0)}). Silent because {silent_reason(r)}."
                     + (f" It worked with: {'; '.join(goods)}." if goods else ""))
    sl = [r for r in silent if not r.get("t1_reached")]
    if sl:
        lines.append(f"  Silent calls that did not reach Target 1: {len(sl)} ({_money(sum(r.get('a_pnl') or 0 for r in sl))})")
        for r in sl:
            lines.append(f"  • {_name(r)}: {_money(r.get('a_pnl') or 0)}. {_why_not_target(r)}.")

    miss = [r for r in alerted if r.get("outcome") != "ALL_TARGETS"]
    lines.append(f"\n\U0001F4E2 <b>Why the alerted calls did what they did</b> ({len(alerted) - len(miss)} of {len(alerted)} hit all targets)")
    if not alerted:
        lines.append("  no alerted calls")
    for r in alerted:
        res = _best_level(r) or "no target"
        ok = r.get("outcome") == "ALL_TARGETS"
        lines.append(f"  • {_name(r)}: {_money(r.get('a_pnl') or 0)}, {res if not ok else 'all targets'}. "
                     + (_why_worked(r) + "." if ok else _why_not_target(r) + "."))

    if follow:
        lines.append(f"\n\u23F1 <b>Exited early - what happened next</b> ({sum(1 for d in follow if d.get('levels_after') and 'SL' not in d['levels_after'])} "
                     f"of {len(follow)} went on to reach a target)")
        lines += [f"  • {_follow_line(d)}" for d in follow]
    lines.append("\n\U0001F4A1 <b>What we learn</b>")
    learned = []
    if not alerted:
        stopped = [r for r in silent if r.get("live_block")]
        under = [r for r in silent if not r.get("live_block") and r.get("variant") != "index_regime" and (r.get("score") or 0) < _threshold(r)]
        regs_n = [r for r in silent if not r.get("live_block") and r.get("variant") == "index_regime"]
        learned.append(f"no alert was sent today. Silent calls: {len(silent)} = {len(stopped)} stopped by a live gate + {len(under)} under the alert score "
                       f"+ {len(regs_n)} regime test(s)" + (f" + {len(silent) - len(stopped) - len(under) - len(regs_n)} other" if len(silent) - len(stopped) - len(under) - len(regs_n) else ""))
    elif sw and not [r for r in alerted if r.get("t1_reached")]:
        learned.append("only silent calls worked today - the alerts missed the day's real movers")
    after_gate = [r for r in sw if "time_gate" in _gate_blocked(r)]
    if after_gate and getattr(config, "LIVE_GATE_TIME", False):
        before = [r for r in sw if r not in after_gate]
        learned.append(f"{len(after_gate)} of the {len(sw)} silent winners entered after the {config.LIVE_GATE_LATEST_ENTRY} cut-off ("
                       f"{_money(sum(r.get('a_pnl') or 0 for r in after_gate))}; the other {len(before)}: {_money(sum(r.get('a_pnl') or 0 for r in before))}) - "
                       f"on the silent calls entered after the cut-off, {sum(1 for r in silent if 'time_gate' in _gate_blocked(r) and r.get('t1_reached'))} of "
                       f"{sum(1 for r in silent if 'time_gate' in _gate_blocked(r))} reached Target 1")
    if sw:
        c = {}
        for r in sw:
            for g in r.get("good_codes") or []:
                c[g] = c.get(g, 0) + 1
        top = [f"{_good_text(g)} ({k})" for g, k in sorted(c.items(), key=lambda kv: -kv[1])[:2]]
        if top:
            learned.append("silent winners had in common: " + ", ".join(top))
    regs = [r for r in tidy_silent([r for r in today if not r.get("alerted") and r.get("variant") == "index_regime"])[0]]
    if regs:
        learned.append(f"regime tests (a bullish/bearish day read, never alerted): {sum(1 for r in regs if r.get('t1_reached'))} of {len(regs)} reached Target 1, "
                       f"{_money(sum(r.get('a_pnl') or 0 for r in regs))} - compare with the alerted calls above")
    ctr = [r for r in alerted if (r.get("score_parts") or {}).get("counter_trend")]
    if ctr:
        learned.append(f"counter-trend alerts: {len(ctr)} taken, {sum(1 for r in ctr if r.get('t1_reached'))} reached Target 1")
    gave_back = [r for r in miss if (r.get("peak_gain_pct") or 0) >= 8 and not r.get("t1_reached")]
    if gave_back:
        learned.append(f"{len(gave_back)} missed call(s) were up 8%+ before reversing - the target or stop geometry may be worth a look")
    if not learned:
        learned.append("nothing stands out from today's trades alone; the pattern needs more days")
    lines += [f"  • {t}" for t in learned]

    recs = recommendations(today, follow)
    lines.append("\n\U0001F527 <b>Recommended tuning</b> <i>(not applied - for Friday's review)</i>")
    if recs:
        for _code, text, n in recs:
            lines.append(f"  • {text} <i>(rests on {n} trade{'s' if n != 1 else ''} today)</i>")
    else:
        lines.append("  • none today: keep the rules and keep collecting evidence")
    lines.append("<i>One day is a small sample. The Friday review counts how often each idea returned before a decision.</i>")
    return "\n".join(lines)


def save_recommendations(rows, day: str, journal_dir: str, follow=None) -> int:
    """Write today's recommendation codes (replacing an earlier write of the same day) for the Friday review."""
    recs = recommendations([r for r in rows if r.get("date") == day], follow)
    path = os.path.join(journal_dir, "lab", "recommendations.jsonl")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    old = []
    if os.path.exists(path):
        with open(path) as fh:
            old = [json.loads(x) for x in fh if x.strip()]
    keep = [x for x in old if x.get("date") != day] + [{"date": day, "code": c, "text": t, "n": n} for c, t, n in recs]
    with open(path, "w") as fh:
        fh.write("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in keep))
    return len(recs)


def weekly_section(journal_dir: str, since: dt.date) -> list:
    """Lines for the weekly review: each tuning idea and on how many days it came back."""
    path = os.path.join(journal_dir, "lab", "recommendations.jsonl")
    if not os.path.exists(path):
        return []
    items = []
    with open(path) as fh:
        for x in fh:
            if x.strip():
                d = json.loads(x)
                if d["date"] >= since.isoformat():
                    items.append(d)
    if not items:
        return ["No tuning ideas were raised this week."]
    by = {}
    for d in items:
        by.setdefault(d["code"], []).append(d)
    return [f"- {code} - came back on {len(ds)} day(s) ({', '.join(sorted({d['date'][5:] for d in ds}))}): {ds[-1]['text']}"
            for code, ds in sorted(by.items(), key=lambda kv: -len(kv[1]))]


def combined_report(rows, day: str, summary_text: str = "", nightly_note: str = "", follow=None) -> str:
    """The ONE message sent when the night session ends: the session summary (the bot's own text: signals, trade ledger, day total, plan comparison,
    health), then what today taught us, then - only when it has something to say - the rule-lab note."""
    parts = [f"\U0001F4CA <b>Day report - {day}</b>"]
    # the bot's own 'silent tracking' line only knows the night session's silent trades; the learning part below covers the whole day
    summary_text = "\n".join(x for x in summary_text.split("\n") if not x.startswith("\U0001F507 Silent tracking"))
    if summary_text.strip():
        parts.append(summary_text.strip())
    parts.append(daily_report(rows, day, final=True, follow=follow))
    try:                                                    # Today / WTD / MTD / since-the-package table (era_report.py), same layout as the stocks bot
        import era_report
        era = era_report.package_lines(rows, day)
        if era:
            parts.append("\n".join(era))
    except Exception as exc:
        print(f"[learning] package era lines skipped (not fatal): {exc}")
    try:                                                    # background candidate rules: a few lines, never changes anything live
        import candidate_report
        extra = candidate_report.day_lines(rows, day, follow or [])
        if extra:
            parts.append("\n".join(extra).strip("\n"))
    except Exception as exc:
        print(f"[learning] candidate lines skipped (not fatal): {exc}")
    if nightly_note.strip():
        parts.append(nightly_note.strip())
    return "\n\n".join(parts)
