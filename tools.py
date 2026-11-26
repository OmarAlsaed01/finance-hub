"""What the finance connector's tools do, in plain Python with no MCP package, so it can
be tested with unittest. mcp_server.py only wraps these functions.

Rules (decided 2026-11-21):
- Read-only: summary, manual_show, manual_check, transactions, cashflow.
- Writes: manual_trueup, manual_snapshot, manual_event. dry_run defaults to True, so a
  caller has to ask for a real write. Writes go only through manual.py, which appends to
  manual_log.csv. `source` is always "claude-chat": it is not an input.
- Only `transactions` returns descriptions, re-cleaned, cut to 64 characters and labeled
  description_untrusted. No write tool takes a description; no tool returns raw files or config.
"""
import argparse
import sqlite3
from datetime import date
from decimal import InvalidOperation

import cashflow as cashflow_mod
import config
import hub
import manual
import manual_model as mm
import registry
import transactions as txn_mod
import watch

SOURCE = "claude-chat"


class ToolError(Exception):
    """A message the caller can act on (bad date, unknown account, deposits to confirm...)."""


def summary(day=None) -> dict:
    """Every balance with its as-of date and source (synced / estimated / snapshot), plus the watch list."""
    con = sqlite3.connect(f"file:{config.DB_PATH}?mode=ro", uri=True) if config.DB_PATH.exists() else None
    try:
        return hub.summary(con, config.load(), manual.load_defs(), manual.read_log(),
                           watch.load(config.ROOT / "watch.toml"), _day(day) or date.today())
    finally:
        if con:
            con.close()


def transactions(account, start, end, pending="both", limit=100) -> dict:
    """Read-only. Descriptions come back only as description_untrusted (see transactions.py)."""
    s, e = _day(start), _day(end)
    if not (s and e) or s > e:
        raise ToolError("start and end are required (YYYY-MM-DD) and start must not be after end")
    with _db() as con:
        try:
            return txn_mod.query(con, registry.account_settings(config.load()), account, s, e, pending, limit)
        except ValueError as err:
            raise ToolError(str(err)) from None


def cashflow(start, end, period="month") -> dict:
    """Money in and out of checking per week or month. Read-only, no descriptions."""
    s, e = _day(start), _day(end)
    if not (s and e) or s > e:
        raise ToolError("start and end are required (YYYY-MM-DD) and start must not be after end")
    with _db() as con:
        try:
            return cashflow_mod.flows(con, registry.account_settings(config.load()), s, e, period)
        except ValueError as err:
            raise ToolError(str(err)) from None


class _db:
    """hub.sqlite opened read-only; a clear error if it doesn't exist yet."""
    def __enter__(self):
        if not config.DB_PATH.exists():
            raise ToolError("no hub.sqlite yet: run a pull first")
        self.con = sqlite3.connect(f"file:{config.DB_PATH}?mode=ro", uri=True)
        return self.con

    def __exit__(self, *exc):
        self.con.close()


def manual_show(day=None) -> list:
    return _run("show", date=day)


def manual_check() -> dict:
    results = _run("check")
    return {"all_passed": all(r["ok"] for r in results), "results": results}


def manual_trueup(account, day, amount, posted=None, none_posted=False, all_posted=False,
                  note="", dry_run=True) -> dict:
    # Over MCP, "which recent deposits are already in this balance?" is a normal question,
    # not an error: return it as data, in this tool's own parameter names (decided 2026-11-21).
    acct = manual.load_defs().get(account)
    if acct and not (posted or none_posted or all_posted):
        window = mm.in_flight_candidates(acct, _day(day))
        if window:
            return {"needs_answer": True, "account": account, "date": str(_day(day)),
                    "deposits": [{"date": str(d), "amount": str(a)} for d, a in window],
                    "how_to_answer": 'Call manual_trueup again with posted=["YYYY-MM-DD", ...] for the '
                                     "deposits already in the balance, or none_posted=true, or all_posted=true.",
                    "saved": False}
    return _run("trueup", [account, day, amount], posted=posted, none_posted=none_posted,
                all_posted=all_posted, note=note, dry_run=dry_run)


def manual_snapshot(account, day, amount, note="", dry_run=True, statement_close=None) -> dict:
    return _run("snapshot", [account, day, amount], note=note, dry_run=dry_run, statement_close=statement_close)


def manual_event(account, day, amount, note="", dry_run=True) -> dict:
    return _run("event", [account, day, amount], note=note, dry_run=dry_run)


def _day(text):
    try:
        return mm.day(text) if text else None
    except ValueError:
        raise ToolError(f"not a date (use YYYY-MM-DD): {text!r}") from None


def _run(command, args=(), date=None, posted=None, none_posted=False, all_posted=False, note="", dry_run=True,
         statement_close=None):
    """Call manual.py exactly as its command line would, with source forced to claude-chat."""
    a = argparse.Namespace(command=command, args=[str(x) for x in args], date=str(_day(date)) if date else None,
                           posted=[_day(p) for p in posted] if posted else None, none_posted=bool(none_posted),
                           all_posted=bool(all_posted), dry_run=bool(dry_run), json=True,
                           source=SOURCE, note=str(note or ""),
                           statement_close=str(_day(statement_close)) if statement_close else None)
    try:
        _, result, _ = manual.run(a, manual.load_defs(), manual.read_log())
    except (manual.UsageError, ValueError) as e:
        raise ToolError(str(e)) from None
    except InvalidOperation:
        raise ToolError(f"not an amount: {args[2] if len(args) > 2 else ''!r}") from None
    return result
