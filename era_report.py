"""The 'Package era' block of the day report (same layout as the Indian-stocks bot's summary):

    Period    Plan A   Plan B   Success      Today / WTD / MTD / Package, then returns, then all history.

Built from the journal's ALERTED trades at the size they were paper-traded (before charges). Success = reached at least Target 1.
A signal that was alerted twice in one scan (two routes, 28 Dec 2026 Natgas) is counted once. Reporting only - nothing here touches the live rules."""
import datetime as dt

import config


def _mins(c):
    try:
        h, m = str(c).split(":")[:2]
        return int(h) * 60 + int(m)
    except (TypeError, ValueError):
        return None


def alerted_rows(rows):
    """Alerted trades, one per contract and entry time (a twin alert within 2 minutes is the same trade; the higher score is kept)."""
    out = []
    for r in sorted((r for r in rows if r.get("alerted") and r.get("a_capital") is not None), key=lambda r: (r["date"], -(r.get("score") or 0))):
        t = _mins(r.get("entry_clock"))
        dup = any(o["date"] == r["date"] and o["symbol"] == r["symbol"] and o.get("option_type") == r.get("option_type")
                  and o.get("strike") == r.get("strike") and t is not None and _mins(o.get("entry_clock")) is not None
                  and abs(_mins(o.get("entry_clock")) - t) <= 2 for o in out)
        if not dup:
            out.append(r)
    return out


def _money(x):
    return f"{'-' if x < 0 else '+'}₹{abs(x):,.0f}"


def _agg(rs):
    n = len(rs)
    ca, cb = sum(r.get("a_capital") or 0 for r in rs), sum(r.get("b_capital") or 0 for r in rs)
    pa, pb = sum(r.get("a_pnl") or 0 for r in rs), sum(r.get("b_pnl") or 0 for r in rs)
    t1 = sum(1 for r in rs if r.get("t1_reached"))
    return dict(n=n, t1=t1, pa=pa, pb=pb, ra=pa / ca * 100 if ca else 0.0, rb=pb / cb * 100 if cb else 0.0,
                succ=f"{t1 * 100 // n}% ({t1}/{n})" if n else "-")


def package_lines(rows, day: str):
    """Lines for the day report; [] when the journal has nothing to show."""
    al = [r for r in alerted_rows(rows) if r["date"] <= day]
    era_from = getattr(config, "PACKAGE_ERA_FROM", None)
    if not al or not era_from or day < era_from:
        return []
    d = dt.date.fromisoformat(day)
    monday = (d - dt.timedelta(days=d.weekday())).isoformat()
    era_start = max(era_from, monday)
    era = [r for r in al if r["date"] >= era_from]
    per = [("Today", [r for r in era if r["date"] == day]),
           ("WTD", [r for r in era if r["date"] >= monday]),
           ("MTD", [r for r in era if r["date"][:7] == day[:7]]),
           (getattr(config, "PACKAGE_ERA_NAME", "Package").capitalize(), era)]
    days_in = len({r["date"] for r in rows if era_from <= r["date"] <= day})
    ag = [(n, _agg(rs)) for n, rs in per]
    t = ["Period       Plan A     Plan B  Success"]
    t += [f"{n:<10}{_money(a['pa']):>10}{_money(a['pb']):>11}  {a['succ']}" for n, a in ag]
    t += ["", "Return            A          B"]
    t += [f"{n:<10}{a['ra']:>+11.1f}%{a['rb']:>+10.1f}%" for n, a in ag]
    allh = _agg(al)
    first = min(r["date"] for r in rows) if rows else al[0]["date"]
    nice = dt.date.fromisoformat(first).strftime("%d %b %Y").lstrip("0")
    era_nice = dt.date.fromisoformat(era_from).strftime("%a %d %b %Y")
    return [f"\U0001F4C8 <b>Package era from {era_nice}</b> (alerted trades, paper, before charges)",
            "<pre>" + "\n".join(t) + "</pre>",
            f"Success = reached at least Target 1. WTD = week from Monday {dt.date.fromisoformat(era_start):%d %b}; MTD = {d:%b %Y}; "
            f"return = profit / money invested; {days_in} trading day{'s' if days_in != 1 else ''} in this table.",
            f"All history since {nice} (before and after the package): Plan A {_money(allh['pa'])} ({allh['ra']:+.1f}%), "
            f"Plan B {_money(allh['pb'])} ({allh['rb']:+.1f}%), success {allh['succ']}."]
