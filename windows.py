"""Decide what to request. Reads hub.sqlite (read-only); asks no network questions.

Spec 3.2 (as decided 2026-11-20): every request covers at most one WINDOW of 45 days,
SimpleFIN's recommended range. The daily request always looks back a full window,
because SimpleFIN filters on the transaction date and some transactions post up to
~37 days later. Older windows are added only to recover an account whose last good
pull is too old, never further back than SimpleFIN keeps history (about 90 days).
"""
import sqlite3
import time
from pathlib import Path
from typing import NamedTuple

DAY = 86400
# 45 days is SimpleFIN's recommended maximum. Stay 1 hour inside it so a boundary
# rounding difference can't trigger the warning (or, later, an error).
WINDOW = 45 * DAY - 3600
MAX_LOOKBACK = 2 * WINDOW  # SimpleFIN keeps about 90 days; asking further back is wasted
OVERLAP = 5 * DAY          # re-request this much before an account's last good pull
PENDING_MARGIN = DAY       # and this much before the oldest pending transaction
CURRENT_SLACK = 3600       # a window ending within this of its request time is "current"


class State(NamedTuple):
    last_good: dict          # account_key -> window_end of its last good non-follow-up pull (or None)
    oldest_pending: int | None
    last_ok: int | None      # when we last got a usable 200 response at all
    needs_backfill: list     # (account_key, account_id) with no good backfill/follow-up yet


def load_state(db_path, seen_in=None) -> State:
    """`seen_in` (a pull_id) limits needs_backfill to accounts that appeared in that pull,
    so an account that vanished (closed) doesn't cost a request every day."""
    if not Path(db_path).exists():
        return State({}, None, None, [])
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        # For recovery planning, only good pulls that were not follow-ups count. A follow-up
        # ends 45 days back, so counting it would ask for that older window twice; an account
        # never good in a daily pull is the follow-up logic's job (needs_backfill), not recovery's.
        last_good = dict(con.execute(
            "SELECT a.account_key, MAX(p.window_end) FROM accounts a "
            "LEFT JOIN balances b ON b.account_key = a.account_key AND b.good = 1 "
            "LEFT JOIN pulls p ON p.pull_id = b.pull_id AND p.ok = 1 AND p.kind != 'followup' "
            "GROUP BY a.account_key"))
        pending = []
        for tdate, fallback in con.execute(
                "SELECT t.transacted_date, p.window_end FROM transactions t "
                "JOIN pulls p ON p.pull_id = t.first_seen_pull WHERE t.pending = 1"):
            pending.append(int(time.mktime(time.strptime(tdate, "%Y-%m-%d"))) if tdate else fallback)
        (last_ok,) = con.execute("SELECT MAX(pulled_at) FROM pulls WHERE ok = 1").fetchone()
        # An account is backfilled only when BOTH halves came back good for it:
        #   newer half: a window ending at its request time (a daily pull, or the first
        #     --backfill window) - not a follow-up;
        #   older half: a window ending about WINDOW before its request time (a follow-up,
        #     the second --backfill window, or a recovery window).
        # Worked out from the data, so whichever half failed is simply asked for again.
        good = ("SELECT 1 FROM balances b JOIN pulls p ON p.pull_id = b.pull_id "
                "WHERE b.account_key = a.account_key AND b.good = 1 AND p.ok = 1 AND ")
        newer = good + "p.kind != 'followup' AND p.pulled_at - p.window_end < ?"
        older = good + "p.pulled_at - p.window_end >= ?"
        sql = (f"SELECT a.account_key, a.account_id FROM accounts a "
               f"WHERE NOT (EXISTS ({newer}) AND EXISTS ({older}))")
        args = [CURRENT_SLACK, WINDOW - CURRENT_SLACK]
        if seen_in:
            sql += " AND a.last_seen_pull = ?"
            args.append(seen_in)
        needs = con.execute(sql + " ORDER BY a.account_key", args).fetchall()
    finally:
        con.close()
    return State(last_good, min(pending) if pending else None, last_ok, needs)


def daily_windows(now: int, last_good: dict, oldest_pending):
    """The daily request(s), newest first. The first is always [now - WINDOW, now)."""
    wins = [(now - WINDOW, now)]
    starts = [t - OVERLAP for t in last_good.values() if t]
    if oldest_pending is not None:
        starts.append(oldest_pending - PENDING_MARGIN)
    need = max(min(starts, default=now), now - MAX_LOOKBACK)
    end = now - WINDOW
    while need < end:  # recovery: an account was broken longer than the window covers
        wins.append((end - WINDOW, end))
        end -= WINDOW
    return wins


def backfill_windows(end: int, count: int = 2):
    """Consecutive windows going back in time, newest first. Two cover SimpleFIN's ~90 days."""
    for _ in range(count):
        yield end - WINDOW, end
        end -= WINDOW


def followup_window(now: int):
    """A new account's follow-up: the older window. The daily request already covered
    the newest one for every account, new ones included."""
    return now - 2 * WINDOW, now - WINDOW
