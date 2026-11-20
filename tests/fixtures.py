"""Invented SimpleFIN responses. No real data anywhere in the tests."""
import json

T0 = 1_800_000_000  # a fixed "now" so tests don't depend on the clock
DAY = 86400


def txn(tid, amount, posted, desc="FAKE CAFE", pending=False, transacted=None):
    t = {"id": tid, "amount": amount, "posted": posted, "description": desc}
    if pending:
        t["pending"] = True
    if transacted:
        t["transacted_at"] = transacted
    return t


def acct(acct_id, conn="conn-1", name="Fake Checking", balance="100.00",
         avail=None, txns=()):
    a = {"id": acct_id, "name": name, "conn_id": conn, "currency": "USD",
         "balance": balance, "balance-date": T0, "transactions": list(txns)}
    if avail is not None:
        a["available-balance"] = avail
    return a


def response(accounts, errlist=()):
    conns = sorted({a["conn_id"] for a in accounts} | {e["conn_id"] for e in errlist if e.get("conn_id")})
    return json.dumps({
        "errlist": list(errlist),
        "connections": [{"conn_id": c, "name": f"Fake Bank {c}", "org_id": f"org-{c}",
                         "org_url": "https://bank.example.test"} for c in conns],
        "accounts": list(accounts)}).encode()
