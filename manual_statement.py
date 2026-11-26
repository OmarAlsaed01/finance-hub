"""Statement balances for unlinked cards, entered by hand (decided 2026-11-26).

  python manual.py snapshot <card> <date> <amount> --statement-close <close date>

writes a log row with type "statement", dated on the close, instead of a snapshot. `date`
is the day Omar read the statement (on or after the close). A statement row never changes
the card's balance: manual_model reads only "snapshot" rows for that.

The card's cycle block then reads the newest statement row for its current close:
statement_balance, payments_since_close (positive events on the card after the close) and
statement_remaining, so its autopay watch item gets an amount like a synced card's.
since_close and charges_since_close stay null: an unlinked card has no transactions.
"""
from decimal import Decimal

import cycles
import manual_model as mm

CENT = Decimal("0.01")


def statement_row(acct, entry, close, entered, amount, note, source, today) -> dict:
    """The log row for a statement, or ValueError if it can't be this card's statement."""
    if acct.get("type") != "snapshot":
        raise ValueError(f"{acct['id']} is not a snapshot account: only an unlinked card takes a statement")
    if entry is None:
        raise ValueError(f"{acct['id']} has no [cycles] entry in config.toml")
    setting = cycles.validate({acct["id"]: entry})[acct["id"]]["close_day"]
    if close > today:
        raise ValueError(f"statement close {close} is in the future")
    if cycles.last_close(setting, close) != close:
        # A typo in the close date would silently never match the cycle, so refuse it.
        raise ValueError(f"{close} is not a close date for {acct['id']} (close_day = {setting}); "
                         f"the last close was {cycles.last_close(setting, today)}")
    if entered < close:
        raise ValueError(f"the date {entered} is before the statement close {close}")
    if amount > 0:
        raise ValueError("a statement owed is negative (or 0.00); got a positive amount")
    return {"date": str(close), "account": acct["id"], "type": "statement", "amount": str(amount),
            "note": note, "source": source}


def apply(block, log, acct_id):
    """Fill an unlinked card's cycle block from its statement row for last_close, if any."""
    close = mm.day(block["last_close"])
    rows = [r for r in mm.rows_of(log, acct_id, "statement") if mm.day(r["date"]) == close]
    if not rows:
        return
    stmt = mm.money(rows[-1]["amount"])
    paid = sum((mm.money(r["amount"]) for r in mm.rows_of(log, acct_id, "event")
                if mm.day(r["date"]) > close and mm.money(r["amount"]) > 0), Decimal(0))
    remaining = min(stmt + paid, Decimal(0)) if stmt < 0 else Decimal(0)
    block.update(statement_balance=str(stmt.quantize(CENT)), payments_since_close=str(paid.quantize(CENT)),
                 statement_remaining=str(remaining.quantize(CENT)), statement_source="entered by hand")
