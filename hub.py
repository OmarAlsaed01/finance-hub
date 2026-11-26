"""The one read-only view Claude reads to answer questions. Never writes anything.

  python hub.py summary [--json] [--date 2026-12-01]

Per account: balance, as-of date and where the number comes from:
  synced     from SimpleFIN (hub.sqlite, opened read-only)
  estimated  projected by manual.py from your last true-up
  snapshot   the last balance you entered (stale after 35 days)
Plus the watch list (watch.toml, watch_log.csv and card autopays; each item has an `id`
that watchlist.py dismiss takes). Excluded accounts are left out; dormant ones are listed with
in_totals = false. Money is a string with two decimals; signs follow SimpleFIN.
"""
import argparse
import json
import sqlite3
import sys
from datetime import date, timedelta
from decimal import Decimal

import autopay
import config
import cycles
import manual_statement
import manual
import manual_model as mm
import registry
import watch
import watch_store
from health import when
from parse_response import local_date


# Every account carries the same keys (null where a field doesn't apply), so a reader never
# has to guess which shape it got. Decided 2026-11-21 (Finance chat QA).
KEYS = ("id", "name", "type", "source", "kind", "status", "label", "in_totals", "balance", "available", "as_of",
        "vested_balance", "last_good_pull", "anchor_date", "days_since_trueup", "unposted_interest_mtd", "last_drift",
        "age_days", "stale", "cycle", "error")
# Which kinds roll up into which total. Unknown or empty kinds go to "other".
GROUPS = {"cash": ("checking", "savings"), "cards_owed": ("card",),
          "invested": ("brokerage", "retirement", "crypto", "hsa")}


def uniform(a) -> dict:
    return {k: a.get(k) for k in KEYS}


def totals(accounts) -> dict:
    """Sums as decimal strings. net_worth = every in_totals balance (cards are negative, so they
    subtract). Dormant accounts only add to not_in_totals. Unposted interest is never counted.
    pending_out = balance - available over cash accounts that report available."""
    t = {k: Decimal(0) for k in ("net_worth", "cash", "cards_owed", "invested", "other", "not_in_totals",
                                 "pending_out")}
    for a in accounts:
        if a["balance"] is None:
            continue
        b = Decimal(a["balance"])
        if not a["in_totals"]:
            t["not_in_totals"] += b
            continue
        t["net_worth"] += b
        t[next((g for g, kinds in GROUPS.items() if a["kind"] in kinds), "other")] += b
        # Money already spoken for in checking/savings: holds and pending debits (balance - available).
        if a["kind"] in GROUPS["cash"] and a.get("available") is not None:
            t["pending_out"] += b - Decimal(a["available"])
    return {k: str(v.quantize(Decimal("0.01"))) for k, v in t.items()}


def _vested(balance_cents, pct):
    """balance x vested_pct, rounded to cents. Net worth keeps the full balance (decided 2026-11-21)."""
    if pct is None:
        return None
    return str((Decimal(balance_cents).scaleb(-2) * pct).quantize(Decimal("0.01")))


def synced(con, settings):
    out = []
    for key, inst, name, good, seen in con.execute(
            "SELECT a.account_key, c.name, a.name, a.last_good_pull, a.last_seen_pull FROM accounts a "
            "LEFT JOIN connections c ON c.conn_id = a.conn_id ORDER BY c.name, a.name"):
        status = registry.status(settings, key)
        if status == "excluded":
            continue
        bal, avail, bdate = con.execute("SELECT balance_cents, available_cents, balance_date FROM balances "
                                        "WHERE account_key = ? AND pull_id = ?", (key, seen)).fetchone()
        out.append({"id": key, "name": f"{inst} / {name}", "type": "synced", "kind": registry.kind(settings, key),
                    "status": status, "in_totals": registry.in_totals(settings, key), "source": "synced",
                    "label": registry.label(settings, key) or None,
                    "balance": str(Decimal(bal).scaleb(-2)),
                    "vested_balance": _vested(bal, registry.vested_pct(settings, key)),
                    "available": None if avail is None else str(Decimal(avail).scaleb(-2)),
                    "as_of": local_date(bdate), "last_good_pull": when(good)})
    return out


def watch_status(con, items, today):
    """Status of each watch item, read-only. Expired items are left out a week after expiry."""
    out = []
    for it in sorted(items, key=lambda i: mm.day(i["date"])):
        st, detail = watch.status(con, it, today)
        expires = mm.day(it["expires"]) if it.get("expires") else mm.day(it["date"]) + timedelta(days=watch.EXPIRY_DAYS)
        if st == "expired-seen" or (st == "missed" and today > expires + timedelta(days=7)):
            continue
        out.append({"id": it.get("id"), "date": str(mm.day(it["date"])), "account": it.get("account", ""), "source": it.get("source", "watch.toml"),
                    "amount": it.get("amount") or None, "note": it.get("note", ""), "status": st, "detail": detail})
    return out


def all_accounts(con, cfg, defs, log, today) -> list:
    """Synced and unlinked accounts, cards with their cycle block (before uniform())."""
    accounts = synced(con, registry.account_settings(cfg)) if con else []
    for acct in defs.values():
        s = manual.summarize(acct, log, today)
        accounts.append(dict(s, kind=acct.get("kind", ""), status="active", in_totals=s.get("balance") is not None))
    add_cycles(con, accounts, cfg.get("cycles") or {}, today, log)
    return accounts


def summary(con, cfg, defs, log, items, today, watch_rows=()) -> dict:
    """items: watch.toml items; watch_rows: watch_log.csv rows (adds and dismisses)."""
    last = con.execute("SELECT pull_id, http_status FROM pulls WHERE kind != 'followup' "
                       "ORDER BY pulled_at DESC LIMIT 1").fetchone() if con else None
    accounts = all_accounts(con, cfg, defs, log, today)
    items = autopay.combine(items, autopay.generated(con, accounts, cfg.get("cycles") or {}), watch_rows)
    accounts = [uniform(a) for a in accounts]
    return {"generated": str(today), "last_pull": when(last[0]) if last else None,
            "last_pull_status": last[1] if last else None, "totals": totals(accounts),
            "accounts": accounts, "watch": watch_status(con, items, today) if con else []}


def add_cycles(con, accounts, entries, today, log=()):
    """Cards with a [cycles] entry get a `cycle` block; synced ones also get a statement balance,
    unlinked ones one entered by hand (manual_statement.py).
    A bad entry becomes {"error": ...} on that card only, so one typo can't take down the summary."""
    for a in accounts:
        if a["id"] not in entries:
            continue
        try:
            c = cycles.validate({a["id"]: entries[a["id"]]})[a["id"]]
        except ValueError as err:
            a["cycle"] = {"error": str(err)}
            continue
        if a["type"] == "synced" and con is not None:
            cents = int(Decimal(a["balance"]).scaleb(2))
            a["cycle"] = cycles.describe(c, today, con, a["id"], cents)
        else:
            a["cycle"] = cycles.describe(c, today)
            if a["type"] != "synced":
                manual_statement.apply(a["cycle"], log, a["id"])


def cycle_line(c) -> str:
    if "error" in c:
        return f"    cycle: {c['error']}"
    # Unlinked cards have dates only; don't print "statement None".
    stmt = "" if c["statement_balance"] is None else f"statement {c['statement_balance']}, "
    since = "" if c["since_close"] is None else f", since close {c['since_close']} (charges {c['charges_since_close']})"
    flags = [] if c["close_confirmed"] else ["close day unconfirmed"]
    flags += [n for n in (c.get("statement_pay_note"), c.get("next_pay_note")) if n]
    return (f"    {stmt}closed {c['last_close']}, due {c['statement_due']}, pay {c['statement_pay_date']}{since}, "
            f"next close {c['next_close']}" + "".join(f"  [{f}]" for f in flags))


def as_text(s) -> str:
    lines = [f"Finance Hub summary {s['generated']} (last pull {s['last_pull']})",
             "Totals: " + ", ".join(f"{k} {v}" for k, v in s["totals"].items()), ""]
    for a in s["accounts"]:
        tag = f"  [{a['label']}]" if a.get("label") else ("" if a.get("in_totals", True) else "  [not in totals]")
        lines.append(f"{a['name']}: {a.get('balance')} ({a['source']}, as of {a.get('as_of')}){tag}")
        if c := a.get("cycle"):
            lines.append(cycle_line(c))
    lines += ["", "Watch list:"] + [f"  {w['status']}: {w['date']} {w['account']} {w['amount'] or ''} {w['note']}"
                                    f"  [{w['id']}]"
                                    for w in s["watch"]]
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["summary"])
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--date", help="the day to report on (default today)")
    a = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    today = mm.day(a.date) if a.date else date.today()
    con = sqlite3.connect(f"file:{config.DB_PATH}?mode=ro", uri=True) if config.DB_PATH.exists() else None
    try:
        s = summary(con, config.load(), manual.load_defs(), manual.read_log(),
                    watch.load(config.ROOT / "watch.toml"), today, watch_store.read_log())
    finally:
        if con:
            con.close()
    print(json.dumps(s, indent=1) if a.json else as_text(s))
    return 0


if __name__ == "__main__":
    sys.exit(main())
