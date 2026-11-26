"""Card statement cycles: close and due dates from config, statement balances from history.

Settings live in config.toml (git-ignored), keyed by the summary id (an account_key for a
synced card, the manual.toml id for an unlinked one), so a due date can move without a
code change:

  [cycles."conn_id/account_id"]
  close_day = 12              # 1-31 or "last" (a short month uses its last day)
  due_day = 5                 # 1-31 or "last"; the due date is the first one after the close
  close_confirmed = true      # false = inferred; summary says so instead of guessing
  saturday_paid_friday = true # issuer pays a Saturday due date the Friday before

Statement balance (synced cards only) = balance - every POSTED transaction dated after the
last close. Pending rows are left out: they are not in the balance either. This needs the
transaction history to reach back to the close; if it doesn't, the statement is null.
"""
import calendar
from datetime import date, timedelta
from decimal import Decimal


def _on(year, month, setting) -> date:
    last = calendar.monthrange(year, month)[1]
    return date(year, month, last if setting == "last" else min(int(setting), last))


def _shift(y, m, by):
    m += by
    return y + (m - 1) // 12, (m - 1) % 12 + 1


def last_close(setting, today) -> date:
    """The newest close date on or before today."""
    for back in range(0, 3):
        d = _on(*_shift(today.year, today.month, -back), setting)
        if d <= today:
            return d
    raise AssertionError("unreachable")


def next_close(setting, today) -> date:
    """The first close date after today."""
    for ahead in range(0, 3):
        d = _on(*_shift(today.year, today.month, ahead), setting)
        if d > today:
            return d
    raise AssertionError("unreachable")


def due_after(setting, close) -> date:
    """The first due date after a close (same month or the next)."""
    return next_close(setting, close)


def pay_date(due, saturday_paid_friday) -> date:
    return due - timedelta(days=1) if saturday_paid_friday and due.weekday() == 5 else due


def validate(cycles) -> dict:
    """config [cycles] -> {id: settings}; raises ValueError with a readable message."""
    out = {}
    for key, c in (cycles or {}).items():
        for field in ("close_day", "due_day"):
            v = c.get(field)
            if not (v == "last" or (isinstance(v, int) and 1 <= v <= 31)):
                raise ValueError(f"config.toml: cycles.{key}.{field} must be 1-31 or \"last\"")
        out[key] = {"close_day": c["close_day"], "due_day": c["due_day"],
                    "close_confirmed": bool(c.get("close_confirmed", False)),
                    "saturday_paid_friday": bool(c.get("saturday_paid_friday", False))}
    return out


def _money(cents):
    return None if cents is None else str(Decimal(cents).scaleb(-2))


def statement(con, account_key, balance_cents, close):
    """(statement_cents, since_close_cents, payments_cents) or None if history is too short.
    payments_cents is every credit after the close: payments, but refunds too."""
    first = con.execute("SELECT MIN(posted_date) FROM transactions WHERE account_key = ? AND pending = 0",
                        (account_key,)).fetchone()[0]
    if first is None or first > close.isoformat():
        return None
    since, paid = con.execute(
        "SELECT COALESCE(SUM(amount_cents), 0), COALESCE(SUM(CASE WHEN amount_cents > 0 THEN amount_cents END), 0) "
        "FROM transactions WHERE account_key = ? AND pending = 0 AND posted_date > ?",
        (account_key, close.isoformat())).fetchone()
    return balance_cents - since, since, paid


def describe(c, today, con=None, account_key=None, balance_cents=None) -> dict:
    """The `cycle` block for one card in hub.py summary."""
    close = last_close(c["close_day"], today)
    due = due_after(c["due_day"], close)
    nclose = next_close(c["close_day"], today)
    ndue = due_after(c["due_day"], nclose)
    out = {"close_day": c["close_day"], "due_day": c["due_day"], "close_confirmed": c["close_confirmed"],
           "last_close": str(close), "statement_due": str(due),
           "statement_pay_date": str(pay_date(due, c["saturday_paid_friday"])),
           "next_close": str(nclose), "next_due": str(ndue),
           "next_pay_date": str(pay_date(ndue, c["saturday_paid_friday"])),
           "statement_balance": None, "since_close": None, "payments_since_close": None,
           "statement_remaining": None,
           "statement_source": "not synced: enter it by hand" if con is None else "history too short"}
    if con is not None and balance_cents is not None:
        s = statement(con, account_key, balance_cents, close)
        if s:
            stmt, since, paid = s
            # A statement owed is negative; payments after the close count against it.
            remaining = min(stmt + paid, 0) if stmt < 0 else 0
            out.update(statement_balance=_money(stmt), since_close=_money(since),
                       payments_since_close=_money(paid), statement_remaining=_money(remaining),
                       statement_source="balance minus transactions posted after last_close")
    return out
