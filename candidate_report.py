"""
candidate_report.py
-------------------
Live rules vs the background CANDIDATE rules (candidate.py), on the same trades. Used by the weekly review (full comparison) and the day report (two lines).

  python candidate_report.py [--journal-dir journal]     prints the full comparison from the journal on disk

Everything is recomputed from the stored rows with today's candidate rules, so the table always reflects the rules named in its header.
"""

import argparse
import json
import os

import candidate
import confirm
import config
import livegates
import quality


def _load(path):
    if not os.path.exists(path):
        return []
    out = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    pass
    return out


def load_journal(journal_dir):
    return _load(os.path.join(journal_dir, "trades.jsonl")), _load(os.path.join(journal_dir, "follow.jsonl"))


def _n(r):
    return f"{r.get('symbol')} {r.get('strike'):g} {r.get('option_type')} ({r.get('entry_clock')})"


def _money(x):
    return f"{'+' if x >= 0 else '-'}₹{abs(round(x)):,}"


def _pnl(rows):
    return sum(r.get("a_pnl") or 0 for r in rows)


def _t1(rows):
    return sum(1 for r in rows if r.get("t1_reached"))


def distinct(rows):
    """One row per strike per day and strategy (the journal logs the same strike several times on a day): the first one."""
    seen, out = set(), []
    for r in sorted(rows, key=lambda r: (r.get("date", ""), r.get("entry_clock", ""))):
        k = (r.get("date"), r.get("symbol"), r.get("option_type"), r.get("strike"), r.get("strategy"))
        if k not in seen:
            seen.add(k)
            out.append(r)
    return out


def _cell(rows):
    if not rows:
        return "none"
    n = len(rows)
    return f"{n} trade{'s' if n != 1 else ''}, {sum(1 for r in rows if (r.get('a_pnl') or 0) > 0)} won, {_t1(rows)} reached T1, {_money(_pnl(rows))}"


def _split(rows):
    cut = config.CANDIDATE_BUILT_ON_UNTIL
    return [r for r in rows if r.get("date", "") <= cut], [r for r in rows if r.get("date", "") > cut]


def live_vs_candidate(rows):
    """Lines comparing the alerted calls with what the candidate rules would have kept."""
    alerted = [r for r in rows if r.get("alerted")]
    lines = []
    for label, part in zip(("up to " + config.CANDIDATE_BUILT_ON_UNTIL + " (the rules were drawn from these - flattering)", "AFTER " + config.CANDIDATE_BUILT_ON_UNTIL + " (the real test)"), _split(alerted)):
        kept = [r for r in part if not candidate.blocked_by(r)]
        blocked = [r for r in part if candidate.blocked_by(r)]
        lines.append(f"- **{label}**")
        lines.append(f"  - live (all alerts): {_cell(part)}")
        lines.append(f"  - candidate would have kept: {_cell(kept)}")
        lines.append(f"  - candidate would have blocked: {_cell(blocked)}")
        if blocked:
            by = {}
            for r in blocked:
                for code in candidate.blocked_by(r):
                    by.setdefault(code, []).append(r)
            for code in candidate.RULES:
                if code in by:
                    rs = by[code]
                    lines.append(f"    - {candidate.RULE_TEXT[code]}: {len(rs)} alert(s), {_t1(rs)} reached T1, {_money(_pnl(rs))} (blocking it would have changed the day by {_money(-_pnl(rs))})")
    return lines


def pattern_check(rows):
    """Does the pattern hold on ALL distinct signals, alerted or silent? pass vs fail on Target 1 rate and P&L."""
    lines = []
    for label, part in zip(("up to " + config.CANDIDATE_BUILT_ON_UNTIL, "AFTER " + config.CANDIDATE_BUILT_ON_UNTIL), _split(distinct(rows))):
        ok = [r for r in part if not candidate.blocked_by(r)]
        bad = [r for r in part if candidate.blocked_by(r)]

        def pct(rs):
            return f"{round(100 * _t1(rs) / len(rs))}%" if rs else "-"
        lines.append(f"- {label}: {len(part)} distinct signals. Passing the candidate rules: {len(ok)}, {pct(ok)} reached T1, {_money(_pnl(ok))}. "
                     f"Failing them: {len(bad)}, {pct(bad)} reached T1, {_money(_pnl(bad))}.")
    return lines


def momexit_check(follow):
    """What holding on would have paid after each momentum exit, split by whether the candidate rule would have held."""
    mo = [d for d in follow if d.get("exit_level") == "MOMEXIT" and d.get("held_pnl") is not None]
    if not mo:
        return ["- no momentum exits with a finished follow-up yet"]
    lines = []
    for label, part in (("candidate rule would have HELD on (down under 7% and open under 30 min)", [d for d in mo if d.get("candidate_defer")]),
                        ("candidate rule would have let the exit stand", [d for d in mo if not d.get("candidate_defer")])):
        if not part:
            lines.append(f"- {label}: none")
            continue
        first_t1 = sum(1 for d in part if d.get("levels_after") and d["levels_after"][0] == "T1")
        lines.append(f"- {label}: {len(part)} exit(s); {first_t1} reached Target 1 before the stop; holding on would have changed the P&L by "
                     f"{_money(sum(d['held_vs_actual'] for d in part))}")
    by_rule = {}
    for d in mo:
        by_rule.setdefault(d.get("exit_rule") or "?", []).append(d)
    lines.append("- by exit rule (E1 market turned, E2 profit given back, E3 no follow-through, E4 momentum collapsed): " +
                 "; ".join(f"{k}: {len(v)} exit(s), holding would have changed P&L by {_money(sum(d['held_vs_actual'] for d in v))}" for k, v in sorted(by_rule.items())))
    return lines


def _auc(pairs):
    pos = [s for s, l in pairs if l]
    neg = [s for s, l in pairs if not l]
    if not pos or not neg:
        return None
    return sum((p > n) + 0.5 * (p == n) for p in pos for n in neg) / (len(pos) * len(neg))


def v2_sets(rows):
    """Daily-trend engine signals scored with the confirmation bonus (score v2): [(row, v1, v2, count, passes_gates)]. Works on stored rows, so history is re-scored."""
    import learning
    out = []
    for r in learning.tidy_silent(rows)[0]:
        res = confirm.row_v2(r)
        if res is None:
            continue
        gates = livegates.blocks({"score_parts": r.get("score_parts")}, r.get("symbol", ""), r.get("strategy", ""), r.get("entry_clock") or "00:00")
        out.append((r, r["score"], res[0], res[1], not gates))
    return out


def v2_lines(rows):
    """Score v1 (today's) vs score v2 (with the confirmation bonus) on the daily-trend engine, by period: the alert sets (after the live gates) and the ranking."""
    sets = v2_sets(rows)
    if not sets:
        return ["- no daily-trend signals with a 15-minute picture yet"]
    thr = config.ALERT_SCORE
    lines = []
    cut = config.CONFIRM_BUILT_ON_UNTIL
    for label, part in ((f"up to {cut} (the bonus was drawn from these - flattering)", [s for s in sets if s[0].get("date", "") <= cut]),
                        (f"AFTER {cut} (the real test)", [s for s in sets if s[0].get("date", "") > cut])):
        lines.append(f"- **{label}**: {len(part)} daily-trend signals")
        if not part:
            continue
        a1 = [s[0] for s in part if s[1] >= thr and s[4]]
        a2 = [s[0] for s in part if s[2] >= thr and s[4]]
        new = [s[0] for s in part if s[2] >= thr > s[1] and s[4]]
        drop = [s[0] for s in part if s[1] >= thr > s[2] and s[4]]
        lines.append(f"  - alerts with today's score (after the live gates): {_cell(a1)}")
        lines.append(f"  - alerts with score v2: {_cell(a2)}")
        lines.append(f"  - newly alerted by v2: {_cell(new)}; dropped by v2: {_cell(drop)}")
        a, b = _auc([(s[1], bool(s[0].get("t1_reached"))) for s in part]), _auc([(s[2], bool(s[0].get("t1_reached"))) for s in part])
        if a is not None:
            lines.append(f"  - how well the score ranks Target-1 winners (0.5 = chance, 1 = perfect): today's {a:.2f}, v2 {b:.2f}")
    return lines


def quality_sets(rows):
    """(row, strict, loose) per distinct mini-size signal of the energy contracts with a known picture (gold/silver are not covered by the rule). strict = the live rule
    (room >= QUALITY_MIN_ROOM_PCT); loose = the background variant (QUALITY_LOOSE_ROOM_PCT)."""
    import learning
    tidy, _, _ = learning.tidy_silent(list(rows))
    out = []
    for r in tidy:
        if r.get("symbol") not in ("CRUDEOILM", "NATGASMINI", "CRUDEOIL", "NATURALGAS"):
            continue
        strict = quality.row_q(r)
        if strict is None:
            continue
        out.append((r, strict, quality.row_q(r, loose=True)))
    return out


def quality_lines(rows):
    """The breakout-with-room rule (quality.py): how signals that pass it did against those that fail, before/after the date it was drawn from, and what it actually alerted."""
    sets = quality_sets(rows)
    if not sets:
        return ["- no signal with a complete 15-minute picture yet"]
    cut = config.QUALITY_BUILT_ON_UNTIL
    lines = []
    for label, part in (("up to " + cut + " (the rule was drawn from these - flattering)", [x for x in sets if x[0].get("date", "") <= cut]),
                        ("AFTER " + cut + " (the real test)", [x for x in sets if x[0].get("date", "") > cut])):
        lines.append(f"- **{label}**")
        lines.append(f"  - passes the rule (room >= {config.QUALITY_MIN_ROOM_PCT:g}%): {_cell([x[0] for x in part if x[1]])}")
        lines.append(f"  - passes with the looser room (>= {config.QUALITY_LOOSE_ROOM_PCT:g}%): {_cell([x[0] for x in part if x[2]])}")
        lines.append(f"  - fails even the looser rule: {_cell([x[0] for x in part if not x[2]])}")
    live = [r for r in rows if r.get("alerted") and r.get("date", "") > cut]
    src = {"quality_regime": "trend-day reading that passed the rule", "quality_promoted": "scored 60-70 and passed the rule"}
    lines.append("- **alerts since the rule went live**")
    lines.append(f"  - all alerts: {_cell(live)}")
    for v, name in src.items():
        part = [r for r in live if r.get("variant") == v]
        if part:
            lines.append(f"  - from the rule ({name}): {_cell(part)}")
    stopped = [r for r in rows if "quality_gate" in (r.get("live_block") or [])]
    if stopped:
        lines.append(f"  - alerts the rule stopped (tracked silently; a negative P&L means it saved that much): {_cell(stopped)}")
    return lines


def live_gate_lines(rows):
    """What the LIVE gates stopped (silent, tagged `live_block`): the money and Target-1 hits we avoided. A negative P&L here means the gates helped."""
    blocked = [r for r in rows if r.get("live_block")]
    if not blocked:
        return ["- no signal has been stopped by a live gate yet"]
    lines = [f"- stopped and tracked silently: {_cell(blocked)}  (if this P&L is negative, the gates saved that much)"]
    by = {}
    for r in blocked:
        for code in r["live_block"]:
            by.setdefault(code, []).append(r)
    for code, rs in sorted(by.items()):
        try:
            import livegates
            name = livegates.TEXT.get(code, code)
        except Exception:
            name = code
        lines.append(f"  - {name}: {_cell(rs)}")
    return lines


def full_lines(rows, follow):
    out = [f"Candidate rules {config.CANDIDATE_VERSION} - running in the background, nothing here was applied to the live alerts."]
    out += ["", "### Live gates (in force since 14 Dec): what they stopped"] + live_gate_lines(rows)
    out += ["", f"### Breakout-with-room rule (quality.py) - {'LIVE' if config.QUALITY_GATE_LIVE or config.QUALITY_PROMOTE_LIVE or config.QUALITY_REGIME_ALERT_LIVE else 'background only'}"] + quality_lines(rows)
    out += ["", f"### Score v2 (confirmation bonus) - {'LIVE' if config.SCORE_CONFIRM_LIVE else 'shadow, not applied'}"] + v2_lines(rows)
    out += ["", "### Live vs candidate (alerted calls; the candidate rules are the older background test)"] + live_vs_candidate(rows)
    out += ["", "### Does the pattern hold on every signal, alerted or silent?"] + pattern_check(rows)
    out += ["", "### Momentum exits: what holding on would have paid"] + momexit_check(follow)
    out += ["", "_Small samples move a lot. The test that counts is the part AFTER the rules were drawn up; the earlier part flatters them because they were built from it._"]
    return out


def day_lines(rows, day, follow):
    """Two or three Telegram lines for the day report ([] when there is nothing to say)."""
    today = [r for r in rows if r.get("date") == day and r.get("alerted")]
    gated = [r for r in rows if r.get("date") == day and r.get("live_block")]
    fol = [d for d in follow if d.get("date") == day and d.get("held_pnl") is not None and d.get("exit_level") == "MOMEXIT"]
    lines = []
    if gated:
        lines += ["\n\U0001F6A7 <b>Live gates</b> <i>(signals stopped and tracked silently)</i>",
                  f"  • {len(gated)} stopped today: {sum(1 for r in gated if r.get('t1_reached'))} would have reached Target 1, {_money(_pnl(gated))} "
                  f"({'the gates saved ' + _money(-_pnl(gated)) if _pnl(gated) < 0 else 'the gates cost ' + _money(_pnl(gated))})"]
    try:
        sets = [s for s in v2_sets([r for r in rows if r.get("date") == day]) if s[4]]
        new = [s for s in sets if s[2] >= config.ALERT_SCORE > s[1]]
        drop = [s for s in sets if s[1] >= config.ALERT_SCORE > s[2]]
        if new or drop:
            lines += [f"\n\U0001F3AF <b>Score v2</b> <i>({'applied' if config.SCORE_CONFIRM_LIVE else 'shadow - not applied'})</i>"]
            if new:
                lines.append(f"  • would have alerted {len(new)} more: " + ", ".join(f"{_n(s[0])} ({s[1]:.0f} -> {s[2]:.0f}, {s[3]}/5 confirmations; {_money(s[0].get('a_pnl') or 0)})" for s in new))
            if drop:
                lines.append(f"  • would have dropped {len(drop)}: " + ", ".join(f"{_n(s[0])} ({s[1]:.0f} -> {s[2]:.0f}; {_money(s[0].get('a_pnl') or 0)})" for s in drop))
    except Exception as exc:
        print(f"[candidate_report] score v2 line skipped (not fatal): {exc}")
    try:
        qs = [x for x in quality_sets([r for r in rows if r.get("date") == day]) if x[1]]
        qa = [r for r in rows if r.get("date") == day and r.get("alerted") and r.get("variant") in ("quality_regime", "quality_promoted")]
        qstop = [r for r in rows if r.get("date") == day and "quality_gate" in (r.get("live_block") or [])]
        if qs or qa or qstop:
            lines += ["\n\U0001F4C8 <b>Breakout-with-room rule</b>"]
            if qs:
                lines.append(f"  • {len(qs)} signal(s) passed it today: {sum(1 for x in qs if x[0].get('t1_reached'))} reached Target 1, {_money(sum(x[0].get('a_pnl') or 0 for x in qs))}")
            if qa:
                lines.append(f"  • alerts it created: {len(qa)} ({sum(1 for r in qa if r.get('t1_reached'))} reached Target 1, {_money(_pnl(qa))})")
            if qstop:
                lines.append(f"  • alerts it stopped: {len(qstop)} ({sum(1 for r in qstop if r.get('t1_reached'))} would have reached Target 1, {_money(_pnl(qstop))})")
    except Exception as exc:
        print(f"[candidate_report] quality line skipped (not fatal): {exc}")
    if not today and not fol:
        return lines
    lines += ["\n\U0001F9EA <b>Candidate rules</b> <i>(background only - nothing changed live)</i>"]
    if today:
        kept = [r for r in today if not candidate.blocked_by(r)]
        blocked = [r for r in today if candidate.blocked_by(r)]
        why = {}
        for r in blocked:
            for c in candidate.blocked_by(r):
                why[c] = why.get(c, 0) + 1
        lines.append(f"  • today live {len(today)} alert(s), {_money(_pnl(today))}; the candidate would have kept {len(kept)} ({_money(_pnl(kept))})"
                     + (f" and blocked {len(blocked)} ({_money(_pnl(blocked))}: " + ", ".join(f"{candidate.RULE_TEXT[c]} x{n}" for c, n in why.items()) + ")" if blocked else ""))
    if fol:
        lines.append(f"  • momentum exits followed: holding on would have changed today's P&L by {_money(sum(d['held_vs_actual'] for d in fol))} "
                     f"({sum(1 for d in fol if d.get('levels_after') and d['levels_after'][0] == 'T1')} of {len(fol)} reached Target 1 before the stop)")
    after = [r for r in rows if r.get("alerted") and r.get("date", "") > config.CANDIDATE_BUILT_ON_UNTIL]
    if len(after) > len(today):
        kept = [r for r in after if not candidate.blocked_by(r)]
        lines.append(f"  • since {config.CANDIDATE_BUILT_ON_UNTIL}: live {len(after)} alerts {_money(_pnl(after))} vs candidate {len(kept)} alerts {_money(_pnl(kept))}")
    return lines


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--journal-dir", default="journal")
    args = ap.parse_args()
    rows, follow = load_journal(args.journal_dir)
    print("\n".join(full_lines(rows, follow)))


if __name__ == "__main__":
    main()
