"""Card statements runway.py hasn't seen yet: estimates of what each autopay will pull.

The CURRENT statement is the autopay watch item (autopay.py) and is counted from the watch
list. This file covers the statements after it, for every card with a cycle and a pay_from:
  next statement   what was charged since the close (charges_since_close) + pending card
                   debits + the card's daily spend average for each day from the start to
                   the next close + the card's recurring entries landing in that time
  later ones       daily average x days in the cycle + recurring entries in the cycle
Each lands on its pay date (after the card's weekend rule) and is labeled an estimate.
Card spend builds up on the card and leaves checking only on a pay date, so it is never also
charged to checking day by day. An unlinked card has no transactions: its statements after
the current one are counted as their recurring part only and also listed in unknown[].
"""
from datetime import timedelta
from decimal import Decimal

import cycles
import manual_model as mm
import recurring


def _recurring_cents(entries, first, last, holidays) -> Decimal:
    """What the card's recurring entries charge from first to last, as a positive amount owed."""
    return -sum((amt for e in entries for _, _, amt in recurring.occurrences(e, first, last, holidays)),
                Decimal(0)) * 100


def statements(card, entry, daily, pending, entries, first, last, holidays) -> tuple:
    """([flows], [unknown]) for one card. card: a summary account with its cycle block.
    daily: the card's spend average in cents per day. pending: pending debits in cents (<= 0).
    Flows: {date, amount_cents (negative = out of checking), label, note}."""
    c = cycles.validate({card["id"]: entry})[card["id"]]
    flows, unknown = [], []
    prev, close = mm.day(card["cycle"]["last_close"]), mm.day(card["cycle"]["next_close"])
    synced = card["type"] == "synced" and card["cycle"].get("charges_since_close") is not None
    while True:
        pay, _ = cycles.pay_date(cycles.due_after(c["due_day"], close), c)
        if pay > last:
            break
        start = first if prev < first else prev + timedelta(days=1)
        rec = _recurring_cents(entries, start, close, holidays)
        caveats = [e["note"] for e in entries if e["note"] and recurring.occurrences(e, start, close, holidays)]
        if prev < first:  # the statement now running
            base = -mm.money(card["cycle"]["charges_since_close"]) * 100 - pending if synced else Decimal(0)
        else:
            base = Decimal(0)
        owed = base + rec + (daily * ((close - start).days + 1) if synced else 0)
        note = f"estimate for the statement closing {close}"
        if not synced:
            unknown.append({"date": str(pay), "card": card["name"],
                            "reason": "unlinked card: only its recurring entries are counted until its statement "
                                      "is entered"})
            note += ", recurring only"
        if caveats:
            note += "; " + "; ".join(caveats)
        if owed > 0:
            flows.append({"date": pay, "amount_cents": -owed, "label": f"autopay {card['name']}", "note": note})
        prev, close = close, cycles.next_close(c["close_day"], close)
    return flows, unknown
