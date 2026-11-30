"""Variable spend for runway.py: the trailing 90-day daily average, per account. Read-only.

Counts POSTED debits on active checking and card accounts, minus everything that isn't
day-to-day spending:
  own transfer    a CHECKING debit with a matching credit (same amount within 1 cent, within
                  3 days) on another of Omar's synced accounts: card payments, moves to savings.
                  A card debit is a purchase, never a transfer, even when an unrelated
                  credit into checking happens to match it.
  exclude pattern a description containing one of [runway] exclude_patterns (payments to
                  unlinked cards, moves to unlinked savings: they have no synced credit)
  recurring       a description containing a recurring entry's `match`: it is projected
                  on its own schedule, so it must not be in the average too
  one-off         a debit Omar marked in [[runway.one_off]] (date and signed amount, optional
                  account): a big payment that won't come back, matched within 3 days
Credits are never spending. Descriptions are only matched here, never returned, and the
patterns are reported by number or label, not by their text. The excluded counts and totals
come back so a pattern that eats real spending (or misses a transfer) shows up.
"""
from datetime import timedelta
from decimal import Decimal

from manual_model import day

WINDOW = 90
PAIR_DAYS = 3


def _paired(debit, credits) -> bool:
    key, d, cents = debit
    return any(k != key and abs(c + cents) <= 1 and abs((cd - d).days) <= PAIR_DAYS for k, cd, c in credits)


def _rule(desc, patterns, matches):
    text = (desc or "").upper()
    for i, p in enumerate(patterns):
        if p and p.upper() in text:
            return f"exclude pattern {i + 1}"
    for label, p in matches:
        if p and p.upper() in text:
            return f"recurring: {label}"
    return None


def _one_off(key, d, cents, one_offs) -> bool:
    return any((k is None or k == key) and abs(c - cents) <= 1 and abs((od - d).days) <= PAIR_DAYS
               for od, c, k in one_offs)


def averages(con, accounts, as_of, patterns=(), matches=(), window=WINDOW, one_offs=()) -> dict:
    """accounts: {account_key: "checking" | "card"} (active, synced). matches: [(label, pattern)].
    one_offs: [(date, cents, account_key or None)].
    Returns daily averages in cents (Decimal) per account and the exclusion report."""
    first = as_of - timedelta(days=window - 1)
    rows = [(k, day(d), c, desc) for k, d, c, desc in con.execute(
        "SELECT account_key, posted_date, amount_cents, description_clean FROM transactions "
        "WHERE pending = 0 AND posted_date BETWEEN ? AND ?",
        (str(first - timedelta(days=PAIR_DAYS)), str(as_of + timedelta(days=PAIR_DAYS))))]
    credits = [(k, d, c) for k, d, c, _ in rows if c > 0]
    spent = {k: 0 for k in accounts}
    excluded = {}
    for k, d, c, desc in rows:
        if k not in accounts or c >= 0 or not first <= d <= as_of:
            continue
        own = accounts[k] == "checking" and _paired((k, d, c), credits)
        rule = "own transfer" if own else "one-off" if _one_off(k, d, c, one_offs) else _rule(desc, patterns, matches)
        if rule:
            e = excluded.setdefault(rule, [0, 0])
            e[0], e[1] = e[0] + 1, e[1] + c
        else:
            spent[k] += c
    oldest = con.execute("SELECT MIN(posted_date) FROM transactions WHERE pending = 0").fetchone()[0]
    covered = window if oldest is None else max(1, min(window, (as_of - day(oldest)).days + 1))
    return {"days_covered": covered,
            "daily": {k: Decimal(-v) / covered for k, v in spent.items()},
            "excluded": [{"rule": r, "count": n, "total": str(Decimal(t).scaleb(-2))}
                         for r, (n, t) in sorted(excluded.items())],
            "kept": {"count": sum(1 for k, d, c, desc in rows if k in accounts and c < 0 and first <= d <= as_of)
                     - sum(n for n, _ in excluded.values()),
                     "total": str(Decimal(sum(spent.values())).scaleb(-2))}}


def one_offs(entries, resolve, errors) -> list:
    """[[runway.one_off]] (date, signed amount, optional account) -> [(date, cents, account_key or None)].
    resolve(text) gives the one account it names, or None; a bad entry is added to errors."""
    found = []
    for i, o in enumerate(entries or []):
        try:
            a = resolve(o["account"]) if o.get("account") else None
            if o.get("account") and a is None:
                raise ValueError("account must name exactly one account")
            found.append((day(o["date"]), int(Decimal(str(o["amount"])) * 100), a["id"] if a else None))
        except (KeyError, ValueError, ArithmeticError) as err:
            errors.append(f"one_off {i + 1}: {err}")
    return found


def pending_debits(con, key) -> int:
    """Pending card debits in cents (negative): charged, not yet in charges_since_close."""
    return con.execute("SELECT COALESCE(SUM(amount_cents), 0) FROM transactions WHERE account_key = ? "
                       "AND pending = 1 AND amount_cents < 0", (key,)).fetchone()[0]
