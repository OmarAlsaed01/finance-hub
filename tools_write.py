"""The connector's write tools (split from tools.py, design part B, 2026-11-26).

Every write is a dry run unless the caller passes dry_run=False, and `source` is forced to
"claude-chat" here: it is never an input. Each goes through the same code as the command
line (manual.py, watchlist.py), so a write over MCP and one from a terminal can't differ.
Nothing here moves money: each write appends one row to a local, git-ignored file.
No write takes description text; watch notes are cleaned and cut to 60 characters.
"""
import argparse
from decimal import InvalidOperation

import manual
import manual_model as mm
import watchlist
from tools import SOURCE, ToolError, _day, _run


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


def watch_add(day, account, note, amount=None, expires=None, dry_run=True) -> dict:
    return _watch(argparse.Namespace(command="add", date=str(_day(day)) if day else None, account=str(account or ""),
                                     note=str(note or ""), amount=None if amount in (None, "") else str(amount),
                                     expires=str(_day(expires)) if expires else None), dry_run)


def watch_dismiss(id, reason, dry_run=True) -> dict:  # noqa: A002 (the tool's parameter name)
    return _watch(argparse.Namespace(command="dismiss", id=str(id or ""), reason=str(reason or "")), dry_run)


def _watch(a, dry_run):
    a.dry_run, a.json, a.source = bool(dry_run), True, SOURCE
    if a.command == "add" and not a.date:
        raise ToolError("date is required (YYYY-MM-DD)")
    try:
        return watchlist.execute(a)[0]
    except (watchlist.UsageError, ValueError) as e:
        raise ToolError(str(e)) from None
    except InvalidOperation:
        raise ToolError(f"not an amount: {a.amount!r}") from None
