"""Accounts SimpleFIN can't see: show estimates, record true-ups, snapshots and events.
Every command runs without prompts, so Claude (or a script) can drive it.

  python manual.py show  [--date D] [--json]
  python manual.py check [--json]
  python manual.py trueup   <account> <date> <amount> (--posted D ... | --none-posted | --all-posted)
  python manual.py snapshot <account> <date> <amount> [--statement-close D]
  python manual.py event    <account> <date> <amount> [--note TEXT]
  writes also take: --dry-run (preview, write nothing), --json, --source NAME (default "manual")

trueup: if scheduled deposits fall within `in_flight_days` before the date, say which are
already in the balance (--posted DATE, repeatable) or --none-posted / --all-posted. Without
one of these it stops with an error listing the dates (exit code 2); it never asks.
Definitions: manual.toml. History: manual_log.csv, append-only. Both git-ignored (real data).
Signs follow SimpleFIN: positive = money in; a card balance you owe is negative.
snapshot --statement-close: the amount is an unlinked card's statement for that close, not its
balance (see manual_statement.py).
"""
import argparse
import json
import sys
from datetime import date
from decimal import InvalidOperation

import config
import manual_model as mm
import manual_statement
# Storage lives in manual_store.py; re-exported so callers can keep using manual.*
from manual_store import DEFS_PATH, FIELDS, LOG_PATH, append, load_defs, read_log  # noqa: F401

class UsageError(Exception):
    """A clear message for the caller instead of a prompt."""


def summarize(acct, log, as_of) -> dict:
    """One account's state as plain values (strings for money). Used by show and hub.py."""
    out = {"id": acct["id"], "name": acct.get("name", acct["id"]), "type": acct.get("type", "projected")}
    if out["type"] == "snapshot":
        s = mm.snapshot(acct, log, as_of)
        if s is None:
            return dict(out, source="snapshot", balance=None, error="no snapshot yet")
        return dict(out, source="snapshot", balance=str(s["balance"]), as_of=str(s["date"]),
                    age_days=s["age_days"], stale=s["stale"])
    try:
        p = mm.project(acct, log, as_of)
    except ValueError as e:
        return dict(out, source="estimated", balance=None, error=str(e))
    ups = mm.rows_of(log, acct["id"], "trueup")
    last = mm.drift(acct, log, ups[-1]) if ups else None
    return dict(out, source="estimated", balance=str(p["balance"]), as_of=str(as_of),
                anchor_date=str(p["anchor_date"]), days_since_trueup=(as_of - p["anchor_date"]).days,
                unposted_interest_mtd=str(p["accrued"].quantize(mm.CENT)), last_drift=str(last[1]) if last else None)


def describe(acct, log, as_of) -> str:
    """One readable line per account (show, health.py)."""
    s = summarize(acct, log, as_of)
    if s.get("error"):
        return f"{s['name']}: {s['error']}"
    if s["source"] == "snapshot":
        return (f"{s['name']}: {s['balance']} as of {s['as_of']} ({s['age_days']} days old)"
                + ("  STALE: enter a new snapshot" if s["stale"] else ""))
    line = f"{s['name']}: {s['balance']} estimated on {s['as_of']}, {s['days_since_trueup']} days since true-up ({s['anchor_date']})"
    if s["unposted_interest_mtd"] != "0.00":
        line += f", +{s['unposted_interest_mtd']} interest earned since the last posting, not in the balance"
    return line + (f", last drift {s['last_drift']}" if s["last_drift"] else "")


def trueup(acct, log, on, amount, posted=None, none_posted=False, all_posted=False, source="manual", note=""):
    """Build a true-up row and its result. Raises UsageError if deposits sit in the in-flight
    window and the caller didn't say which of them are already in the balance."""
    window = mm.in_flight_candidates(acct, on)
    dates = [d for d, _ in window]
    listed = ", ".join(f"{d} ({a})" for d, a in window) or "none"
    if all_posted:
        not_posted = []
    elif none_posted:
        not_posted = dates
    elif posted:
        unknown = [str(d) for d in posted if d not in dates]
        if unknown:
            raise UsageError(f"--posted {', '.join(unknown)} is not a scheduled deposit in the window: {listed}")
        not_posted = [d for d in dates if d not in posted]
    elif window:
        raise UsageError(f"Scheduled deposits in the in-flight window: {listed}. Say which are in the balance: "
                         "--posted DATE (repeat for each), --none-posted, or --all-posted.")
    else:
        not_posted = []
    row = {"date": on.isoformat(), "account": acct["id"], "type": "trueup", "amount": str(amount),
           "not_included": ";".join(str(d) for d in sorted(not_posted)), "note": note, "source": source}
    d = mm.drift(acct, log + [row], row)
    return row, {"account": acct["id"], "date": str(on), "actual": str(amount),
                 "projected": str(d[0]) if d else None, "drift": str(d[1]) if d else None,
                 "not_posted": [str(x) for x in sorted(not_posted)], "first_trueup": d is None}


def check(defs, log) -> list:
    """Every `expect` line: {account, date, expected, got, ok}."""
    out = []
    for acct in defs.values():
        for e in acct.get("expect", []):
            on, want = mm.day(e["date"]), mm.money(e["balance"])
            got = summarize(acct, log, on).get("balance")
            out.append({"account": acct["id"], "date": str(on), "expected": str(want), "got": got,
                        "ok": got is not None and mm.money(got) == want})
    return out


def run(a, defs, log):
    """Do one command. Returns (exit_code, result, text)."""
    if a.command == "show":
        on = mm.day(a.date) if a.date else date.today()
        return 0, [summarize(x, log, on) for x in defs.values()], "\n".join(describe(x, log, on) for x in defs.values())
    if a.command == "check":
        res = check(defs, log)
        text = "\n".join(f"{'PASS' if r['ok'] else 'FAIL'} {r['account']} on {r['date']}: expected {r['expected']}, got {r['got']}" for r in res)
        return (0 if all(r["ok"] for r in res) else 1), res, text
    if len(a.args) != 3 or a.args[0] not in defs:
        raise UsageError(f"usage: manual.py {a.command} <account> <date> <amount>; accounts: {', '.join(defs) or 'none'}")
    acct, on, amount = defs[a.args[0]], mm.day(a.args[1]), mm.money(a.args[2])
    close = getattr(a, "statement_close", None)
    if close and a.command != "snapshot":
        raise UsageError("--statement-close only goes with snapshot")
    if close:
        entry = (config.load().get("cycles") or {}).get(acct["id"])
        row = manual_statement.statement_row(acct, entry, mm.day(close), on, amount, a.note, a.source, date.today())
        res, text = dict(row), f"statement {acct['id']} closed {row['date']} {amount}"
    elif a.command == "trueup":
        row, res = trueup(acct, log, on, amount, a.posted, a.none_posted, a.all_posted, a.source, a.note)
        text = "First true-up: this becomes the anchor." if res["first_trueup"] else \
            f"Projected {res['projected']}; actual {res['actual']}; drift {res['drift']} (deposits not yet posted excluded)."
    else:
        row = {"date": str(on), "account": acct["id"], "type": a.command, "amount": str(amount), "note": a.note, "source": a.source}
        res, text = dict(row), f"{a.command} {acct['id']} {on} {amount}"
    if not a.dry_run:
        append(row)
    res["saved"] = not a.dry_run
    return 0, res, text + ("  (dry run: nothing saved)" if a.dry_run else f"  Saved to {LOG_PATH.name}.")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["show", "check", "trueup", "snapshot", "event"])
    ap.add_argument("args", nargs="*")
    ap.add_argument("--date", help="show: the day to project to (default today)")
    ap.add_argument("--posted", action="append", type=mm.day, help="trueup: a deposit date already in the balance")
    ap.add_argument("--none-posted", action="store_true")
    ap.add_argument("--all-posted", action="store_true")
    ap.add_argument("--statement-close", help="snapshot: the amount is the statement for this close date")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--source", default="manual", help='who is writing, e.g. "claude-chat"')
    ap.add_argument("--note", default="")
    a = ap.parse_args(argv)
    try:
        code, result, text = run(a, load_defs(), read_log())
    except (UsageError, ValueError, InvalidOperation) as e:
        msg = str(e) if not isinstance(e, InvalidOperation) else "the amount is not a number"
        print(json.dumps({"error": msg}) if a.json else f"error: {msg}")
        return 2
    print(json.dumps(result, indent=1) if a.json else text)
    return code


if __name__ == "__main__":
    sys.exit(main())
