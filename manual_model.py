"""Math for accounts SimpleFIN can't see (an HSA at a non-linked provider, a savings account,
a card). Pure functions: no files, no printing. Money is Decimal, never float.

Two kinds of account (definitions in manual.toml, history in manual_log.csv):
  projected: the newest true-up (an actual balance on a date) is the anchor; scheduled flows,
             one-off events and, optionally, interest are added. Always labeled "estimated".
  snapshot:  the last balance you entered; stale after `stale_days` (default 35).
Log rows are dicts: date, account, type (trueup | snapshot | event), amount, not_included, note.
"""
import calendar
from datetime import date, timedelta
from decimal import ROUND_HALF_EVEN, Decimal, getcontext

getcontext().prec = 34  # plenty of digits for fractional powers of (1 + APY)
CENT = Decimal("0.01")


def money(x) -> Decimal:
    """'1234.56' -> Decimal('1234.56'). Floats are refused so binary rounding can't sneak in."""
    if isinstance(x, float):
        raise TypeError("pass money as a string, not a float")
    return Decimal(str(x).strip()).quantize(CENT, rounding=ROUND_HALF_EVEN)


def day(x) -> date:
    return x if isinstance(x, date) else date.fromisoformat(str(x).strip())


def _dates(text):
    return [day(s) for s in str(text or "").split(";") if s.strip()]


# ---- scheduled flows ------------------------------------------------------------------

def flow_dates(flow, after, through):
    """Dates of one flow inside (after, through]. A flow is either
    {"amount", "dates": [...]}  or  {"amount", "every_days", "start", "stop" (optional)}."""
    if "dates" in flow:
        found = [day(d) for d in flow["dates"]]
    else:
        found, d = [], day(flow["start"])
        stop = min(day(flow["stop"]), through) if flow.get("stop") else through
        while d <= stop:
            found.append(d)
            d += timedelta(days=int(flow["every_days"]))
    return [d for d in found if after < d <= through]


def scheduled(acct, after, through):
    """[(date, amount)] for all of the account's scheduled flows in (after, through], by date."""
    return sorted((d, money(f["amount"])) for f in acct.get("flow", [])
                  for d in flow_dates(f, after, through))


def in_flight_candidates(acct, on):
    """Scheduled deposits dated within `in_flight_days` (default 5) up to a true-up date. Only
    these might not have posted yet; older ones are assumed to be in the balance."""
    cutoff = int(acct.get("in_flight_days", 5))
    return [(d, a) for d, a in scheduled(acct, on - timedelta(days=cutoff + 1), on) if a > 0]


# ---- interest -------------------------------------------------------------------------

def apy_on(acct, d):
    """The APY in effect on day d: the newest [[account.apy]] entry whose `from` is <= d."""
    rate = None
    for e in sorted(acct.get("apy", []), key=lambda e: day(e["from"])):
        if day(e["from"]) <= d:
            rate = Decimal(str(e["rate"]))
    return rate


def daily_factor(apy) -> Decimal:
    """Daily compounding at an APY:  f = (1 + APY)^(1/365) - 1.
    365 days of it multiply to exactly 1 + APY, so one month of n days with a constant
    balance B earns  B * ((1 + APY)^(n/365) - 1)."""
    return (1 + apy) ** (Decimal(1) / 365) - 1


def is_posting_day(acct, d) -> bool:
    """Interest posts on `interest_posting_day`: "last" (default) or a day number."""
    want = acct.get("interest_posting_day", "last")
    last = calendar.monthrange(d.year, d.month)[1]
    return d.day == (last if want == "last" else min(int(want), last))


# ---- projection -----------------------------------------------------------------------

def rows_of(log, acct_id, kind):
    """The account's log rows of one type, oldest first (same-day rows keep file order)."""
    return sorted((r for r in log if r["account"] == acct_id and r["type"] == kind),
                  key=lambda r: day(r["date"]))


def anchor(log, acct_id, as_of):
    rows = [r for r in rows_of(log, acct_id, "trueup") if day(r["date"]) <= as_of]
    return rows[-1] if rows else None


def project(acct, log, as_of):
    """Estimated balance at the end of `as_of`. Returns balance, accrued (earned, not yet
    posted), anchor_date and anchor_amount."""
    a = anchor(log, acct["id"], as_of)
    if a is None:
        raise ValueError(f"{acct['id']}: no true-up on or before {as_of}")
    start, bal = day(a["date"]), money(a["amount"])
    changes = {}
    for d, amt in scheduled(acct, start, as_of):
        changes[d] = changes.get(d, 0) + amt
    # Deposits the true-up said had NOT posted yet are still coming: add them the next day.
    late = set(_dates(a.get("not_included")))
    for d, amt in scheduled(acct, start - timedelta(days=60), start):
        if d in late:
            changes[start + timedelta(days=1)] = changes.get(start + timedelta(days=1), 0) + amt
    for r in rows_of(log, acct["id"], "event"):
        if start < day(r["date"]) <= as_of:
            changes[day(r["date"])] = changes.get(day(r["date"]), 0) + money(r["amount"])

    accrued = Decimal(0)
    if not acct.get("apy"):
        bal += sum((v for d, v in changes.items() if d <= as_of), Decimal(0))
        return {"balance": bal, "accrued": accrued, "anchor_date": start, "anchor_amount": money(a["amount"])}
    # Assumption (decided 2026-11-21): the anchor balance held since the day after the last
    # interest posting (the 1st, when interest posts on the last day of the month), so the
    # first posting is a full period of interest, not just the days after the anchor.
    d = start
    while not is_posting_day(acct, d - timedelta(days=1)):
        d -= timedelta(days=1)
    while d <= as_of:
        if d > start:
            bal += changes.get(d, 0)
        accrued += (bal + accrued) * daily_factor(apy_on(acct, d) or 0)
        if is_posting_day(acct, d):
            bal += accrued.quantize(CENT, rounding=ROUND_HALF_EVEN)  # rounded only when it posts
            accrued = Decimal(0)
        d += timedelta(days=1)
    return {"balance": bal, "accrued": accrued, "anchor_date": start, "anchor_amount": money(a["amount"])}


def in_flight_total(acct, row) -> Decimal:
    late = set(_dates(row.get("not_included")))
    return sum((a for d, a in in_flight_candidates(acct, day(row["date"])) if d in late), Decimal(0))


def drift(acct, log, row):
    """For a true-up row: (projected, drift), where drift = actual - (projected - in flight).
    projected comes from the previous anchor only; deposits the true-up says hadn't posted
    are in flight, not model error. None if there is no earlier anchor."""
    earlier = [r for r in log if not (r["account"] == acct["id"] and r["type"] == "trueup"
                                      and day(r["date"]) >= day(row["date"]))]
    if anchor(earlier, acct["id"], day(row["date"])) is None:
        return None
    projected = project(acct, earlier, day(row["date"]))["balance"]
    return projected, money(row["amount"]) - (projected - in_flight_total(acct, row))


def snapshot(acct, log, as_of):
    rows = [r for r in rows_of(log, acct["id"], "snapshot") if day(r["date"]) <= as_of]
    if not rows:
        return None
    r = rows[-1]
    age = (as_of - day(r["date"])).days
    return {"balance": money(r["amount"]), "date": day(r["date"]), "age_days": age,
            "stale": age > int(acct.get("stale_days", 35))}
