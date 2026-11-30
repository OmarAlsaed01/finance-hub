"""Runway: checking projected day by day, its low point and free cash. Read-only.

  python runway.py [--days 90] [--date 2026-12-01] [--json]

Start = active checking balances minus what is already pending out of them (holds). Each
day adds, in this order: recurring entries on checking (recurring.py), card autopays (the
current statement from the watch list, later ones estimated in runway_cards.py), watch items
with a signed amount, and checking's own variable spend (spend.py). Card spend leaves
checking only on a pay date. Nothing is written; config lives in [runway] in config.toml:
holidays, exclude_patterns, floors (account -> amount kept aside) and [[runway.recurring]].
Every number is an estimate built on those assumptions, and the output lists them.
"""
import argparse
import json
import sys
from datetime import date, timedelta
from decimal import Decimal

import manual_model as mm
import recurring
import runway_cards
import runway_view
import spend

MAX_DAYS = 120
OPEN = ("pending", "not yet seen")


def find(accounts, text):
    """The one account an id or a name part names, or None (watch items and config use both)."""
    t = str(text).replace("(manual)", "").strip().lower()
    hits = [a for a in accounts if a["id"].lower() == t] or \
        [a for a in accounts if t and t in str(a["name"]).lower()]
    return hits[0] if len(hits) == 1 else None


def _signed(w):
    """A watch item's signed amount, or None if its direction is unknown (an unsigned watch.toml amount)."""
    text = str(w["amount"]).strip()
    if w["source"] == "cycle":
        return -abs(mm.money(text))
    if w["source"] == "watch_log" or text[:1] in "+-":
        return mm.money(text)
    return None


def project(s, cfg, con, first, days=90) -> dict:
    """s: hub.summary for `first`. con: hub.sqlite (read-only) or None."""
    if not 1 <= int(days) <= MAX_DAYS:
        raise ValueError(f"days must be 1-{MAX_DAYS}")
    last = first + timedelta(days=int(days) - 1)
    rc = cfg.get("runway") or {}
    holidays = {mm.day(d) for d in rc.get("holidays") or []}
    accounts = s["accounts"]
    checking = [a for a in accounts if a["kind"] == "checking" and a["in_totals"] and a["balance"] is not None]
    ids = {a["id"] for a in checking}
    balance = sum((mm.money(a["balance"]) for a in checking), Decimal(0))
    held = sum((mm.money(a["balance"]) - mm.money(a["available"]) for a in checking if a["available"] is not None),
               Decimal(0))
    as_of = max((mm.day(a["as_of"]) for a in checking), default=first)
    out = {k: [] for k in ("possible_double_count", "unknown", "skipped", "recurring_errors", "assumptions")}
    entries, out["recurring_errors"] = recurring.validate(rc.get("recurring"))
    on_checking, on_card = [], {}
    for e in entries:
        a = find(accounts, e["account"])
        if a and a["id"] in ids:
            on_checking.append(e)
        elif a and a["kind"] == "card" and a.get("cycle") and "error" not in a["cycle"]:
            on_card.setdefault(a["id"], []).append(e)
        else:
            out["recurring_errors"].append(f"{e['label']}: account must be one checking account or a card with a cycle")
            continue
        out["assumptions"].append({"label": e["label"], "account": a["name"], "note": e["note"],
                                   "amounts": [{"from": str(d), "value": str(v)} for d, v in e["amounts"]
                                               if d <= last]})
    flows = {first + timedelta(days=i): [] for i in range(int(days))}

    def add(d, kind, label, amount, note="", **flags):
        if d > last:
            return
        flows[max(d, first)].append(dict({"kind": kind, "label": label, "amount": amount, "note": note}, **flags))
        if amount < 0 and abs((d - as_of).days) <= 1 and held >= -amount:
            out["possible_double_count"].append({"date": str(d), "label": label, "amount": str(amount),
                                                 "why": "a hold already in pending_out may be this item"})

    watched = []
    for w in s["watch"]:
        a = find(accounts, w["account"])
        if not (a and a["id"] in ids):
            continue
        if not w.get("amount"):  # an autopay with no amount shows as a reminder
            if w["source"] == "cycle" and w["status"] != "missed":
                out["unknown"].append({"date": w["date"], "card": w["note"], "reason": "statement amount not known"})
            continue
        if w["status"] not in OPEN:
            continue
        amount = _signed(w)
        if amount is None:
            out["skipped"].append({"id": w["id"], "date": w["date"], "reason": "amount has no sign: write -12.34 "
                                   "for money out, +12.34 for money in"})
            continue
        watched.append((mm.day(w["date"]), amount))
        add(mm.day(w["date"]), "autopay" if w["source"] == "cycle" else "watch", w["note"][:100], amount, w["id"])
    for e in on_checking:
        for lands, _, amount in recurring.occurrences(e, first, last, holidays):
            if not any(abs((d - lands).days) <= 1 and amt == amount for d, amt in watched):
                add(lands, "recurring", e["label"], amount, e["note"], assumption=True)
    kinds = {a["id"]: a["kind"] for a in accounts
             if a["type"] == "synced" and a["status"] == "active" and a["kind"] in ("checking", "card")}
    sp = spend.averages(con, kinds, as_of, rc.get("exclude_patterns") or [],
                        [(e["label"], e["match"]) for e in entries], one_offs=spend.one_offs(rc.get("one_off"), lambda t: find(accounts, t), out["recurring_errors"])) if con else None
    daily = sp["daily"] if sp else {}
    for a in accounts:
        entry = (cfg.get("cycles") or {}).get(a["id"]) or {}
        pay_from = find(accounts, entry.get("pay_from") or "")
        if a["kind"] != "card" or not a.get("cycle") or "error" in a["cycle"] or not (pay_from and pay_from["id"] in ids):
            continue
        cents, unknown = runway_cards.statements(a, entry, daily.get(a["id"], Decimal(0)),
                                                 spend.pending_debits(con, a["id"]) if con else 0,
                                                 on_card.get(a["id"], []), first, last, holidays)
        out["unknown"] += unknown
        for f in cents:
            add(f["date"], "autopay estimate", f["label"], (f["amount_cents"] / 100).quantize(Decimal("0.01")),
                f["note"], estimate=True)
    checking_daily = (sum((daily.get(i, Decimal(0)) for i in ids), Decimal(0)) / 100).quantize(Decimal("0.01"))
    if checking_daily:
        for d in flows:
            flows[d].append({"kind": "spend", "label": "checking variable spend (90-day average)",
                             "amount": -checking_daily, "note": "", "assumption": True})
    return runway_view.assemble(out, cfg, accounts, find, balance, held, as_of, flows, entries, sp, first)


def main(argv=None) -> int:
    import tools  # local: tools imports this module
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--days", type=int, default=90)
    ap.add_argument("--date", help="start day (default today)")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    r = tools.runway(a.days, a.date)
    print(json.dumps(r, indent=1) if a.json else runway_view.as_text(r))
    return 0


if __name__ == "__main__":
    sys.exit(main())
