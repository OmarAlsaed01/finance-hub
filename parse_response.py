"""Pure helpers that read one SimpleFIN v2 response object. No files, no database.

Rules (spec section 2): money becomes integer cents through Decimal, never
float; signs are kept exactly as sent; all text goes through clean_text.
"""
import time
from decimal import Decimal, InvalidOperation, ROUND_HALF_EVEN

from clean_text import clean

# Unscoped errlist codes that are notices about the request, not data failures.
# Kept in code (not config.toml) so the database stays a function of raw/ alone.
# gen.api: "Requested date range exceeds recommended range of 45 days" (seen 2026-11-19).
KNOWN_NOTICES = frozenset({"gen.api"})


def cents(value) -> int:
    """'-12.30' -> -1230. Decimal keeps this exact; float would not."""
    try:
        return int((Decimal(str(value)) * 100).quantize(Decimal(1), rounding=ROUND_HALF_EVEN))
    except InvalidOperation:
        raise ValueError("an amount in the response is not a number") from None


def local_date(ts):
    """Epoch seconds -> 'YYYY-MM-DD' in this PC's time zone. 0 or missing -> None."""
    ts = int(ts or 0)
    return time.strftime("%Y-%m-%d", time.localtime(ts)) if ts > 0 else None


def parse_errors(data: dict):
    """errlist entries (plus v1-style 'errors' strings) as plain dicts."""
    out = []
    for e in data.get("errlist") or []:
        if isinstance(e, dict):
            out.append({"code": clean(str(e.get("code", ""))), "msg": clean(e.get("msg")),
                        "conn_id": str(e.get("conn_id") or ""),
                        "account_id": str(e.get("account_id") or "")})
    for s in data.get("errors") or []:
        out.append({"code": "legacy", "msg": clean(s), "conn_id": "", "account_id": ""})
    return out


def error_applies(err: dict, conn_id: str, account_id: str) -> bool:
    """Does this error make the account's data untrustworthy in this pull?
    Spec 3.2: an entry naming the account or its connection counts. An entry naming
    neither counts for EVERY account, unless its code is a known notice. Why the
    asymmetry: spoiling too much only widens the next window; missing a real error
    could leave a permanent hole in the data."""
    if not err["conn_id"] and not err["account_id"]:
        return err["code"] not in KNOWN_NOTICES
    if err["conn_id"] and err["conn_id"] != conn_id:
        return False
    return not err["account_id"] or err["account_id"] == account_id


def account_fields(acct: dict) -> dict:
    avail = acct.get("available-balance")
    return {"account_id": str(acct["id"]), "conn_id": str(acct.get("conn_id") or ""),
            "name": clean(acct.get("name")), "currency": clean(str(acct.get("currency", ""))),
            "balance_cents": cents(acct["balance"]),
            "available_cents": None if avail in (None, "") else cents(avail),
            "balance_date": int(acct["balance-date"]) if acct.get("balance-date") else None}


def holdings_fields(acct: dict):
    """[(symbol, shares)] from an account's optional `holdings` list (investment accounts).
    Only these two fields are kept; shares stay an exact decimal string."""
    out = []
    for h in acct.get("holdings") or []:
        if not isinstance(h, dict) or h.get("shares") in (None, ""):
            continue
        try:
            shares = Decimal(str(h["shares"]))
        except InvalidOperation:
            continue  # a malformed holding must not stop the rebuild; it just isn't counted
        out.append((clean(str(h.get("symbol") or "")), str(shares)))
    return out


def txn_fields(txn: dict) -> dict:
    posted = int(txn.get("posted") or 0)
    return {"txn_id": str(txn["id"]), "posted_date": local_date(posted),
            "transacted_date": local_date(txn.get("transacted_at")),
            "amount_cents": cents(txn["amount"]),
            "description_clean": clean(txn.get("description")),
            # posted == 0 means pending even if the pending flag is missing
            "pending": int(bool(txn.get("pending")) or posted == 0)}
