"""Weekly-meeting figures: day by day, week / month-to-date / year-to-date, and new package vs old logic.

    python weekly_stats.py --journal-dir <dir with trades.jsonl>  [--through 2026-12-31]
    (fetch the journal first:  git show origin/journal-data:journal/trades.jsonl > <dir>/trades.jsonl)

Everything is ENERGY only (Crude + Natgas minis, QUALITY_SYMBOLS), each signal counted once (learning.tidy_silent), before charges,
at mini size - so the numbers are comparable day to day. They will differ from the bot's own ledger, which also holds the full-size twins.
Gold and silver are left out (they dominate raw totals and never alert).

Three series:
  NEW      the package that is live since NEW_LIVE_FROM: real alerts from that date; before it, a REPLAY of what the breakout-with-room
           rule would have alerted (drawn from that data, so flattering - marked 'replay').
  OLD      the original rules, no live gates and no breakout rule: before the gates started it is the real alerts; after, the real alerts
           plus the signals the gates/rule stopped (score >= the alert bar). A rough replay: the one-alert-per-name rule is applied by overlap.
  REAL     what was actually alerted, mini-sized.
"""
import argparse
import collections
import datetime as dt
import json
import os

import config
import learning
import quality

NEW_LIVE_FROM = "2026-12-28"
GATES_FROM = "2026-12-14"
ENERGY = tuple(config.QUALITY_SYMBOLS)


def load(path):
    rows = [json.loads(l) for l in open(path) if l.strip()]
    rows, _, _ = learning.tidy_silent(rows)
    return [r for r in rows if r.get("symbol") in ENERGY and not r.get("scaled_from_full_size") and r.get("a_capital")]


def _mins(clock):
    try:
        h, m = str(clock).split(":")[:2]
        return int(h) * 60 + int(m)
    except (TypeError, ValueError):
        return None


def one_at_a_time(rows):
    """Apply 'one open call per name': skip a signal that starts while the same name's earlier chosen call is still open."""
    out, busy = [], {}
    for r in sorted(rows, key=lambda r: (r["date"], _mins(r.get("entry_clock")) or 0)):
        key = (r["date"], r["symbol"])
        start = _mins(r.get("entry_clock")) or 0
        if key in busy and start < busy[key]:
            continue
        end = _mins(r.get("exit_clock"))
        busy[key] = end if end is not None else 24 * 60
        out.append(r)
    return out


def series_real(rows):
    return [r for r in rows if r.get("alerted")]


def series_old(rows):
    pick = []
    for r in rows:
        if r.get("variant") == "index_regime" or r.get("variant") in ("quality_regime", "quality_promoted"):
            continue
        if r.get("alerted"):
            pick.append(r)
        elif r["date"] >= GATES_FROM and (r.get("score") or 0) >= config.ALERT_SCORE:
            codes = [c for c in (r.get("live_block") or []) if c != "fullsize_twin"]
            if codes:
                pick.append(r)
    return one_at_a_time(pick)


def series_new(rows):
    pick = []
    for r in rows:
        if r["date"] >= NEW_LIVE_FROM:
            if r.get("alerted"):
                pick.append(r)
            continue
        q = quality.row_q(r)
        if not q:
            continue
        if r.get("variant") == "index_regime":
            pick.append(r)
        elif (r.get("score") or 0) >= config.QUALITY_PROMOTE_MIN_SCORE:
            pick.append(r)
    return one_at_a_time(pick)


def stats(rs):
    n = len(rs)
    if not n:
        return dict(n=0, t1=0, wins=0, cap=0.0, ret=0.0, pnl=0.0, pct=0.0, avg=0.0, avg_win=0.0, avg_loss=0.0, peak=0.0, dip=0.0)
    rets = [r["a_pnl"] / r["a_capital"] * 100 for r in rs]
    w = [x for x in rets if x > 0]
    l = [x for x in rets if x <= 0]
    peaks = [r["peak_gain_pct"] for r in rs if r.get("peak_gain_pct") is not None]
    dips = [r["worst_dip_pct"] for r in rs if r.get("worst_dip_pct") is not None]
    cap = sum(r["a_capital"] for r in rs)
    pnl = sum(r["a_pnl"] for r in rs)
    return dict(n=n, t1=sum(1 for r in rs if r.get("t1_reached")), wins=len(w), cap=cap, ret=cap + pnl, pnl=pnl,
                pct=pnl / cap * 100 if cap else 0.0, avg=sum(rets) / n, avg_win=sum(w) / len(w) if w else 0.0,
                avg_loss=sum(l) / len(l) if l else 0.0, peak=sum(peaks) / len(peaks) if peaks else 0.0,
                dip=sum(dips) / len(dips) if dips else 0.0)


def rs_(x):
    return f"{'-' if x < 0 else '+'}₹{abs(x):,.0f}"


def pc(x):
    return f"{x:+.1f}%"


def by_day(rs):
    d = collections.defaultdict(list)
    for r in rs:
        d[r["date"]].append(r)
    return d


def tidy(raw):
    rows, _, _ = learning.tidy_silent(raw)
    return [r for r in rows if r.get("symbol") in ENERGY and not r.get("scaled_from_full_size") and r.get("a_capital")]


def report_md(raw_rows, through=None):
    """The full markdown report from journal rows already in memory (used by weekly_review for the journal/weekly file)."""
    import contextlib
    import io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        _print_report(tidy(raw_rows), through)
    return buf.getvalue()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--journal-dir", required=True)
    ap.add_argument("--through", default=None, help="last date to include (default: last date in the journal)")
    a = ap.parse_args()
    _print_report(load(os.path.join(a.journal_dir, "trades.jsonl")), a.through)


def _print_report(rows, through=None):
    days = sorted({r["date"] for r in rows})
    last = through or days[-1]
    days = [d for d in days if d <= last]
    new, old, real = (by_day(f(rows)) for f in (series_new, series_old, series_real))
    print(f"# Weekly figures through {last} - energy only, mini size, before charges\n")
    print("## Day by day - the new package\n")
    print("`replay` = what the rule would have alerted (drawn from this data, flattering); `live` = real alerts since", NEW_LIVE_FROM)
    print("\n| Date | Mode | Trades | Reached T1 | Invested | Returned | P&L | Return | Cumulative P&L |")
    print("|---|---|---|---|---|---|---|---|---|")
    cum = 0.0
    for d in days:
        s = stats(new.get(d, []))
        cum += s["pnl"]
        t1 = f"{s['t1']} of {s['n']} ({s['t1'] * 100 // s['n']}%)" if s["n"] else "-"
        mode = "live" if d >= NEW_LIVE_FROM else "replay"
        print(f"| {d[5:]} | {mode} | {s['n']} | {t1} | ₹{s['cap']:,.0f} | ₹{s['ret']:,.0f} | {rs_(s['pnl'])} | {pc(s['pct']) if s['n'] else '-'} | {rs_(cum)} |")
    print("\n## Day by day - new package vs old logic vs what you actually got\n")
    print("| Date | Real alerts (trades, P&L) | Old logic (trades, P&L) | New package (trades, P&L) | Cumulative real | Cumulative old | Cumulative new |")
    print("|---|---|---|---|---|---|---|")
    c = dict(real=0.0, old=0.0, new=0.0)
    for d in days:
        sr, so, sn = stats(real.get(d, [])), stats(old.get(d, [])), stats(new.get(d, []))
        c["real"] += sr["pnl"]; c["old"] += so["pnl"]; c["new"] += sn["pnl"]
        print(f"| {d[5:]} | {sr['n']}, {rs_(sr['pnl'])} | {so['n']}, {rs_(so['pnl'])} | {sn['n']}, {rs_(sn['pnl'])} | {rs_(c['real'])} | {rs_(c['old'])} | {rs_(c['new'])} |")

    d_last = dt.date.fromisoformat(last)
    iso = d_last.isocalendar()[:2]
    periods = [("This week", lambda d: dt.date.fromisoformat(d).isocalendar()[:2] == iso),
               (f"Month to date ({d_last:%b %Y})", lambda d: d[:7] == last[:7]),
               (f"Year to date ({d_last.year})", lambda d: d[:4] == last[:4])]
    print("\n## Week, month-to-date, year-to-date\n")
    print("| Period | Package | Trades | Reached T1 | Wins | Invested | Returned | P&L | Return | Avg per trade | Avg win | Avg loss | Avg peak move | Avg worst dip |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for name, f in periods:
        for label, ser in (("New", new), ("Old logic", old), ("Real", real)):
            rs = [r for d, v in ser.items() if f(d) and d <= last for r in v]
            s = stats(rs)
            t1 = f"{s['t1']} ({s['t1'] * 100 // s['n']}%)" if s["n"] else "-"
            wins = f"{s['wins']} ({s['wins'] * 100 // s['n']}%)" if s["n"] else "-"
            print(f"| {name} | {label} | {s['n']} | {t1} | {wins} | ₹{s['cap']:,.0f} | ₹{s['ret']:,.0f} | {rs_(s['pnl'])} | {pc(s['pct'])} | {pc(s['avg'])} | {pc(s['avg_win'])} | {pc(s['avg_loss'])} | {pc(s['peak'])} | {pc(s['dip'])} |")
    print("\n_Avg peak move = the average best price reached after entry; avg worst dip = the average deepest drop after entry (both % from entry)._")
    print("_New before 28 Dec and Old after 14 Dec are replays; read only the live part (28 Dec on) as a real test._")


if __name__ == "__main__":
    main()
