"""Recurring flows for runway.py: [[runway.recurring]] entries in config.toml (git-ignored).

These are Omar's assumptions (pay, bills, contributions), never inferred from transactions.
Each entry has exactly one schedule and a list of dated amounts:

  every_days = 14     + anchor = 2026-01-07     every N days from the anchor
  day_of_month = 15   (1-31 or "last")          once a month, clamped to short months
  every_months = 12   + anchor = 2026-04-09     every N months on the anchor's day (12 = yearly)

  [[runway.recurring.amount]]   signed: + in, - out. Each applies from its date until the
  value = "-40.00"              next one; a date before the first `from` has no flow.
  from = 2026-01-01

Optional: start, stop (on the scheduled date), skip = [dates], burn (monthly burn counts
outflows and leaves out money in by default: burn = false keeps an outflow out, e.g. a
contribution to savings; burn = true counts money in as an offset), burn_share = "0.5" (only
that part counts in burn: a bill someone else pays half of), match = "TEXT" (runway leaves transactions
whose description contains it out of the variable-spend average; never returned), and
shift = "prior_business_day" (a weekend or a date in [runway] holidays moves to the business
day before; the amount is the one in force on the scheduled date), note = "..." (a caveat
shown with the entry, at most 80 characters).
A bad entry is reported in errors and left out; it never fails the tool.
"""
import calendar
from datetime import date, timedelta
from decimal import Decimal

import manual_model as mm

SCHEDULES = ("every_days", "day_of_month", "every_months")
DAYS_PER_MONTH = Decimal("365.25") / 12


def _month_day(year, month, setting) -> date:
    last = calendar.monthrange(year, month)[1]
    return date(year, month, last if setting == "last" else min(int(setting), last))


def _one(e, i) -> dict:
    label = str(e.get("label") or f"entry {i + 1}")[:40]
    found = [s for s in SCHEDULES if s in e]
    if len(found) != 1:
        raise ValueError(f"{label}: needs exactly one of every_days, day_of_month, every_months")
    kind, value = found[0], e[found[0]]
    if kind == "day_of_month":
        if not (value == "last" or (isinstance(value, int) and 1 <= value <= 31)):
            raise ValueError(f"{label}: day_of_month must be 1-31 or \"last\"")
    elif not (isinstance(value, int) and value >= 1) or "anchor" not in e:
        raise ValueError(f"{label}: {kind} must be a whole number of 1 or more, with an anchor date")
    amounts = sorted(((mm.day(a["from"]), mm.money(a["value"])) for a in e.get("amount") or []), key=lambda x: x[0])
    if not amounts:
        raise ValueError(f"{label}: needs at least one [[runway.recurring.amount]]")
    if len({d for d, _ in amounts}) != len(amounts):
        raise ValueError(f"{label}: two amounts have the same `from` date")
    if e.get("shift") not in (None, "prior_business_day"):
        raise ValueError(f"{label}: shift must be \"prior_business_day\"")
    if not str(e.get("account") or "").strip():
        raise ValueError(f"{label}: needs an account")
    return {"label": label, "account": str(e["account"]), "kind": kind, "every": value,
            "anchor": mm.day(e["anchor"]) if "anchor" in e else None,
            "start": mm.day(e["start"]) if e.get("start") else None,
            "stop": mm.day(e["stop"]) if e.get("stop") else None,
            "skip": {mm.day(d) for d in e.get("skip") or []}, "shift": e.get("shift"),
            "amounts": amounts, "burn": e.get("burn"), "burn_share": _share(label, e.get("burn_share", "1")),
            "note": str(e.get("note") or "")[:80], "match": str(e.get("match") or "")}


def _share(label, text) -> Decimal:
    share = mm.money(text)
    if not 0 <= share <= 1:
        raise ValueError(f"{label}: burn_share must be between 0 and 1")
    return share


def validate(entries) -> tuple:
    """([valid entries], [error strings])."""
    good, errors = [], []
    for i, e in enumerate(entries or []):
        try:
            good.append(_one(e, i))
        except (ValueError, KeyError, TypeError, ArithmeticError) as err:
            errors.append(str(err) if isinstance(err, ValueError) else f"entry {i + 1}: {err!r}")
    return good, errors


def amount_on(e, d):
    """The signed amount in force on d, or None before the first `from`."""
    found = None
    for start, value in e["amounts"]:
        if start <= d:
            found = value
    return found


def _scheduled(e, first, last):
    """Scheduled dates from first to last, inclusive."""
    if e["kind"] == "every_days":
        n, d = e["every"], e["anchor"]
        if d < first:
            d += timedelta(days=-(-(first - d).days // n) * n)
        while d <= last:
            yield d
            d += timedelta(days=n)
        return
    y, m = first.year, first.month
    while True:
        if e["kind"] == "day_of_month":
            d = _month_day(y, m, e["every"])
        else:
            a = e["anchor"]
            months = (y - a.year) * 12 + m - a.month
            d = _month_day(y, m, a.day) if months >= 0 and months % e["every"] == 0 else None
        if d and d > last:
            return
        if d and d >= first:
            yield d
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


def shifted(d, holidays) -> date:
    while d.weekday() >= 5 or d in holidays:
        d -= timedelta(days=1)
    return d


def occurrences(e, first, last, holidays=()) -> list:
    """[(date it lands, scheduled date, signed amount)] landing from first to last."""
    holidays, out = set(holidays), []
    for d in _scheduled(e, first, last + timedelta(days=10)):  # a shift can pull a later date in
        if d in e["skip"] or (e["start"] and d < e["start"]) or (e["stop"] and d > e["stop"]):
            continue
        amount = amount_on(e, d)
        lands = shifted(d, holidays) if e["shift"] else d
        if amount is not None and first <= lands <= last:
            out.append((lands, d, amount))
    return out


def burn(e, d) -> Decimal:
    """What the entry adds to monthly burn on d (positive = spending): its burn_share of the
    amount in force, as a monthly figure (yearly / 12, weekly x 4.35). 0 once stopped, and for
    money in unless burn = true, and for outflows with burn = false."""
    amount = amount_on(e, d)
    counts = e["burn"] if e["burn"] is not None else (amount is not None and amount < 0)
    if amount is None or not counts or (e["stop"] and e["stop"] < d):
        return Decimal(0)
    return -monthly(e, amount) * e["burn_share"]


def monthly(e, amount) -> Decimal:
    if e["kind"] == "every_days":
        return amount * DAYS_PER_MONTH / e["every"]
    return amount / (e["every"] if e["kind"] == "every_months" else 1)
