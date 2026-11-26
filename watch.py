"""Transactions you expect to see (watch.toml, git-ignored). Used by health.py.

  [[item]]
  date = 2026-11-30
  account = "CHECKING"   # an account key, or part of the account name
  amount = "12.34"       # optional; matched on its absolute value, +/- $0.01
  note = "card autopay"
  expires = 2026-12-07   # optional; default: date + 7 days

Status (decided 2026-11-21):
  seen          a matching transaction dated within +/- 3 days of `date`
  pending       not seen, and the +/- 3 day window hasn't passed yet
  not yet seen  the window has passed, but the item hasn't expired
  missed        expired without a match: shown once, then dropped
Items without an amount can't be matched; they show as reminders until they expire.
"""
import tomllib
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import manual_model as mm

WINDOW_DAYS = 3
EXPIRY_DAYS = 7


def load(path) -> list:
    if not Path(path).exists():
        return []
    with open(path, "rb") as f:
        return tomllib.load(f).get("item", [])


def item_id(it) -> str:
    """Stable id so a 'missed' item is reported only once."""
    return f"{mm.day(it['date'])}|{it.get('account', '')}|{it.get('amount', '')}|{it.get('note', '')}"


def find_match(con, it):
    """(date, account name) of a matching transaction, or None."""
    d = mm.day(it["date"])
    cents = int(mm.money(it["amount"]) * 100)
    text = str(it.get("account", ""))
    row = con.execute(
        "SELECT COALESCE(t.posted_date, t.transacted_date), a.name FROM transactions t "
        "JOIN accounts a ON a.account_key = t.account_key "
        "WHERE (a.account_key = ? OR instr(lower(a.name), lower(?)) > 0) "
        "AND ABS(ABS(t.amount_cents) - ?) <= 1 "
        "AND COALESCE(t.posted_date, t.transacted_date) BETWEEN ? AND ? "
        "ORDER BY 1 LIMIT 1",
        (text, text, abs(cents), str(d - timedelta(days=WINDOW_DAYS)), str(d + timedelta(days=WINDOW_DAYS)))).fetchone()
    return row


def status(con, it, today):
    """(status, detail) for one item on `today`."""
    d = mm.day(it["date"])
    expires = mm.day(it["expires"]) if it.get("expires") else d + timedelta(days=EXPIRY_DAYS)
    match = find_match(con, it) if it.get("amount") else None
    if today > expires:
        return ("expired-seen", "") if match else ("missed", f"expired {expires}")
    if match:
        return "seen", f"on {match[0]} in {match[1]}"
    if not it.get("amount"):
        return "reminder", f"no amount to match; expires {expires}"
    if today <= d + timedelta(days=WINDOW_DAYS):
        return "pending", f"window runs to {d + timedelta(days=WINDOW_DAYS)}"
    return "not yet seen", f"expires {expires}"


def share_counts(con, key):
    """Total shares in the account's two newest pulls that carried holdings, newest first."""
    pulls = [r[0] for r in con.execute(
        "SELECT h.pull_id FROM holdings h JOIN pulls p ON p.pull_id = h.pull_id WHERE h.account_key = ? "
        "GROUP BY h.pull_id ORDER BY MAX(p.window_end) DESC LIMIT 2", (key,))]
    return [sum((Decimal(s) for (s,) in con.execute(
        "SELECT shares FROM holdings WHERE pull_id = ? AND account_key = ?", (p, key))), Decimal(0)) for p in pulls]


def dormant_flags(con, rule, key, title, balance_cents):
    """Health lines for a dormant account. rule "nonzero" (default): any balance is news.
    rule "zero_or_shares" (unvested RSUs, decided 2026-11-21): the value moves with the stock,
    so only the balance reaching $0 or the share count changing is news."""
    if rule == "nonzero":
        return [f"- **Dormant account has a balance:** {title}"] if balance_cents else []
    out = []
    if balance_cents == 0:
        out.append(f"- **Dormant account went to $0:** {title} (shares vested or moved?)")
    counts = share_counts(con, key)
    if len(counts) == 2 and counts[0] != counts[1]:
        out.append(f"- **Share count changed:** {title} ({counts[1]} -> {counts[0]})")
    return out


def transfer_flags(con, defs, today, days=45):
    """Recent synced transactions matching an unlinked account's `transfer_pattern` where
    money came IN (amount > 0): a transfer back from that account. None has been seen yet,
    so health asks you to confirm the direction (decided 2026-11-21)."""
    out = []
    for acct in defs.values():
        pattern = acct.get("transfer_pattern")
        if not pattern:
            continue
        for d, cents, name in con.execute(
                "SELECT COALESCE(t.posted_date, t.transacted_date), t.amount_cents, a.name FROM transactions t "
                "JOIN accounts a ON a.account_key = t.account_key "
                "WHERE instr(upper(t.description_clean), upper(?)) > 0 AND t.amount_cents > 0 "
                "AND COALESCE(t.posted_date, t.transacted_date) >= ? ORDER BY 1",
                (pattern, str(today - timedelta(days=days)))):
            amount = Decimal(cents).scaleb(-2)  # cents -> dollars, exact
            out.append(f"- **Confirm direction:** {d} +{amount:,} into {name} matches \"{pattern}\": "
                       f"a transfer back from {acct.get('name', acct['id'])}?")
    return out


def lines(con, items, today, reported: set):
    """Markdown lines for the watch list, and the updated set of item ids already reported
    as missed. Expired items are dropped; a missed one is shown exactly once first."""
    out, reported = [], set(reported)
    for it in sorted(items, key=lambda i: mm.day(i["date"])):
        st, detail = status(con, it, today)
        if st == "expired-seen" or (st == "missed" and item_id(it) in reported):
            continue
        if st == "missed":
            reported.add(item_id(it))
        amount = f" {mm.money(it['amount']):,}" if it.get("amount") else ""
        out.append(f"- **{st}**: {mm.day(it['date'])} {it.get('account', '')}{amount}, {it.get('note', '')} ({detail})")
    return out, reported
