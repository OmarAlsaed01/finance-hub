"""Watch items for card autopays, built from statement cycles (decided 2026-11-26). Read-only.

Every card with a [cycles] entry and a `pay_from` account gets one item for its current
statement: date = statement_pay_date, account = pay_from, amount = what autopay should pull.
They are made fresh on every summary or health run and never written to watch.toml, so a
new statement replaces the old item by itself.

Amount = statement balance minus credits posted after the close and more than WINDOW_DAYS
before the pay date (early payments). The autopay itself posts inside the window, so it
can't cancel its own item. Paid in full early -> no item. No statement balance (an unlinked
card without a statement entered, or history too short) -> an item with no amount, which
shows as a reminder. An unlinked card's amount is its statement_remaining (manual_statement.py).

A hand-written watch.toml item for the same account on the same date wins, so an amount
typed in by hand is never doubled or overridden. Same date only: two cards paid from one
account a day apart must both stay on the list.
"""
from datetime import timedelta
from decimal import Decimal

import manual_model as mm
from watch import WINDOW_DAYS


def _early_credits(con, account_key, close, pay) -> int:
    return con.execute(
        "SELECT COALESCE(SUM(amount_cents), 0) FROM transactions WHERE account_key = ? AND pending = 0 "
        "AND amount_cents > 0 AND posted_date > ? AND posted_date < ?",
        (account_key, close, str(mm.day(pay) - timedelta(days=WINDOW_DAYS)))).fetchone()[0]


def generated(con, accounts, entries) -> list:
    """Watch items for cards whose cycle is set and whose [cycles] entry names pay_from."""
    out = []
    for a in accounts:
        c, pay_from = a.get("cycle"), (entries.get(a["id"]) or {}).get("pay_from")
        if not c or "error" in c or not pay_from:
            continue
        item = {"date": c["statement_pay_date"], "account": str(pay_from), "source": "cycle",
                "note": f"autopay for {a['name']}, statement closed {c['last_close']}"}
        if c.get("statement_source") == "entered by hand":
            # Unlinked card: payments are manual events, already in statement_remaining.
            owed = -int(Decimal(c["statement_remaining"]).scaleb(2))
            if owed <= 0:
                continue
            item["amount"] = str(Decimal(owed).scaleb(-2))
        elif c.get("statement_balance") is not None and con is not None:
            owed = -int(Decimal(c["statement_balance"]).scaleb(2))  # a card owed is negative
            owed -= _early_credits(con, a["id"], c["last_close"], c["statement_pay_date"])
            if owed <= 0:
                continue  # paid already (or the card is in credit): nothing to pull
            item["amount"] = str(Decimal(owed).scaleb(-2))
        out.append(item)
    return out


def watch_items(con, cfg, defs, log, items, today) -> list:
    """watch.toml items plus autopay items, for callers outside hub.summary (health.py)."""
    import hub  # local: hub imports this module
    return merge(items, generated(con, hub.all_accounts(con, cfg, defs, log, today), cfg.get("cycles") or {}))


def merge(manual_items, auto_items) -> list:
    """watch.toml items plus generated ones, minus generated ones a hand-written item covers."""
    def covered(g):
        return any(str(m.get("account", "")).strip().lower() == g["account"].strip().lower()
                   and mm.day(m["date"]) == mm.day(g["date"]) for m in manual_items)
    return list(manual_items) + [g for g in auto_items if not covered(g)]
