"""runway.py's output: the days walked through, low point, floors, free cash, burn and text view.

Free cash = each [runway.floors] account's balance minus its floor (negative parts count).
Liquid cash = those accounts' full balances. Burn (a month of spending, no income) =
variable spend x 30.44 + every recurring entry's burn share (recurring.burn). Runway months
= free cash / burn, and liquid cash / burn as a second line. The checking floor (floors on
checking accounts) flags days below it. Money is a string with two decimals.
"""
from decimal import Decimal

import manual_model as mm
import recurring

CENT = Decimal("0.01")


def _m(x) -> str:
    return str(Decimal(x).quantize(CENT))


def _floors(rc, accounts, find):
    parts, errors = [], []
    for text, floor in (rc.get("floors") or {}).items():
        a = find(accounts, text)
        if a is None or a["balance"] is None:
            errors.append(f"floors: {text!r} must name exactly one account with a balance")
            continue
        bal, fl = mm.money(a["balance"]), mm.money(floor)
        parts.append({"account": a["name"], "id": a["id"], "kind": a["kind"], "balance": bal, "floor": fl})
    return parts, errors


def _months(cash, burn):
    return None if burn <= 0 else float((cash / burn).quantize(Decimal("0.1")))


def assemble(out, cfg, accounts, find, balance, held, as_of, flows, entries, sp, first) -> dict:
    rc = cfg.get("runway") or {}
    parts, errors = _floors(rc, accounts, find)
    out["recurring_errors"] += errors
    floor = sum((p["floor"] for p in parts if p["kind"] == "checking"), Decimal(0))
    run, days, below = balance - held, [], []
    low = None
    for d in sorted(flows):
        items = flows[d]
        money_in = sum((i["amount"] for i in items if i["amount"] > 0), Decimal(0))
        money_out = sum((i["amount"] for i in items if i["amount"] < 0), Decimal(0))
        run += money_in + money_out
        under = bool(parts) and run < floor
        if under:
            below.append({"date": str(d), "balance": _m(run)})
        if low is None or run < low[1]:
            low = (d, run)
        days.append({"date": str(d), "in": _m(money_in), "out": _m(money_out), "balance": _m(run),
                     "below_floor": under, "variable_spend": _m(sum((i["amount"] for i in items
                                                                   if i["kind"] == "spend"), Decimal(0))),
                     "items": [dict(i, amount=_m(i["amount"])) for i in items if i["kind"] != "spend"]})
    first_zero = next((x["date"] for x in days if Decimal(x["balance"]) < 0), None)
    daily = sp["daily"] if sp else {}
    variable = sum(daily.values(), Decimal(0)) / 100 * recurring.DAYS_PER_MONTH
    rec = sum((recurring.burn(e, first) for e in entries), Decimal(0))
    burn = variable + rec
    free = sum((p["balance"] - p["floor"] for p in parts), Decimal(0))
    liquid = sum((p["balance"] for p in parts), Decimal(0))
    names = {a["id"]: a["name"] for a in accounts}
    return dict(out, **{
        "start": {"balance": _m(balance), "pending_out": _m(held), "start_balance": _m(balance - held),
                  "as_of": str(as_of), "first_day": str(first)},
        "low": {"date": str(low[0]), "balance": _m(low[1])} if low else None,
        "first_below_zero": first_zero, "checking_floor": _m(floor) if parts else None, "below_floor": below,
        "free_cash": {"total": _m(free), "parts": [{"account": p["account"], "balance": _m(p["balance"]),
                                                    "floor": _m(p["floor"]), "free": _m(p["balance"] - p["floor"])}
                                                   for p in parts]},
        "liquid_cash": _m(liquid),
        "burn": {"monthly": _m(burn), "variable_monthly": _m(variable), "recurring_monthly": _m(rec)},
        "runway_months": _months(free, burn), "liquid_runway_months": _months(liquid, burn),
        "variable_spend": None if sp is None else {
            "days_covered": sp["days_covered"],
            "daily": [{"account": names.get(k, k), "average": _m(v / 100)} for k, v in sorted(daily.items())],
            "excluded": sp["excluded"], "kept": sp["kept"]},
        "days": days,
        "note": "A projection from Omar's assumptions in config.toml, the card cycles and the watch list. "
                "Items marked assumption or estimate are not known amounts."})


def as_text(r) -> str:
    st, low = r["start"], r["low"]
    lines = [f"Runway from {st['first_day']}: checking {st['balance']} minus pending {st['pending_out']} = "
             f"{st['start_balance']} (as of {st['as_of']})",
             f"Low: {low['balance']} on {low['date']}" if low else "Low: none",
             f"Below the floor ({r['checking_floor']}): " + (", ".join(b["date"] for b in r["below_floor"]) or "never"),
             f"Free cash {r['free_cash']['total']}, liquid {r['liquid_cash']}, burn {r['burn']['monthly']}/month, "
             f"runway {r['runway_months']} months ({r['liquid_runway_months']} on liquid cash)", ""]
    for d in r["days"]:
        flag = "  [below floor]" if d["below_floor"] else ""
        lines.append(f"{d['date']}  {d['balance']:>10}{flag}")
        lines += [f"    {i['amount']:>10}  {i['kind']}: {i['label']}" for i in d["items"]]
    for key in ("unknown", "skipped", "possible_double_count", "recurring_errors"):
        lines += [f"{key}: {x}" for x in r[key]]
    return "\n".join(lines)
