"""Money in and out of checking per week or month, for the weekly review. Read-only.

Counts POSTED transactions on active accounts whose kind is "checking". Transfers between
Omar's own accounts (card payments, moves to savings) are real outflows of checking, so they
are included: this is checking's cash flow, not spending. No descriptions are returned.
"""
from datetime import date, timedelta
from decimal import Decimal

import registry

PERIODS = ("week", "month")


def _bucket(day: str, period: str) -> str:
    d = date.fromisoformat(day)
    return str(d - timedelta(days=d.weekday())) if period == "week" else day[:7]


def flows(con, settings, start, end, period="month") -> dict:
    if period not in PERIODS:
        raise ValueError("period must be week or month")
    keys = [k for (k,) in con.execute("SELECT account_key FROM accounts")
            if registry.kind(settings, k) == "checking" and registry.status(settings, k) == "active"]
    buckets = {}
    for key in keys:
        for day, cents in con.execute(
                "SELECT posted_date, amount_cents FROM transactions WHERE account_key = ? AND pending = 0 "
                "AND posted_date BETWEEN ? AND ?", (key, str(start), str(end))):
            b = buckets.setdefault(_bucket(day, period), [0, 0])
            b[0 if cents > 0 else 1] += cents
    money = lambda c: str(Decimal(c).scaleb(-2))  # noqa: E731
    rows = [{"period_start": k, "money_in": money(i), "money_out": money(o), "net": money(i + o)}
            for k, (i, o) in sorted(buckets.items())]
    return {"period": period, "start": str(start), "end": str(end), "accounts": len(keys),
            "note": "Checking only, posted only. Card payments and transfers to savings count as money out.",
            "rows": rows}
