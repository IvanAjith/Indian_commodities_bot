"""Writes journal/widget.json - the small file the iPhone widget reads (no secrets, public like the rest of the journal-data branch).

    python widget_feed.py <journal dir>          (rule_lab.py calls it at the end of every session)

One entry per journal day: Plan A and Plan B P&L of the ALERTED trades (paper, before charges, actual size - the same numbers as the day report's
package table) and the number of trades. The widget adds the days up itself for Today / Week / Month / Year, so a new day or a new year needs no new file."""
import collections
import datetime as dt
import json
import os
import sys

import era_report
import weekly_review as wr

KEEP_DAYS = 400


def build(rows):
    per = collections.defaultdict(lambda: [0.0, 0.0, 0])
    for r in rows:
        per[r["date"]]                                   # every journal day is listed, with 0 when nothing was alerted
    for r in era_report.alerted_rows(rows):
        p = per[r["date"]]
        p[0] += r.get("a_pnl") or 0
        p[1] += r.get("b_pnl") or 0
        p[2] += 1
    days = [{"d": d, "a": round(v[0]), "b": round(v[1]), "n": v[2]} for d, v in sorted(per.items())][-KEEP_DAYS:]
    return {"at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "days": days}


def write(journal_dir):
    rows = wr.load(journal_dir)
    if not rows:
        return None
    data = build(rows)
    path = os.path.join(journal_dir, "widget.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, separators=(",", ":"))
    return path


if __name__ == "__main__":
    print(write(sys.argv[1] if len(sys.argv) > 1 else "journal") or "no journal rows")
