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
import config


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
