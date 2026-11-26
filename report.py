"""The first-pull report (spec section 4). Read-only. Prints names, flags, counts and
dates only: no description text, no amounts, so it is safe to paste into the Finance chat.

  python report.py
"""
import sqlite3
import sys
import time

import config
import registry
from parse_response import KNOWN_NOTICES


def _yn(flag):
    return "yes" if flag else "no"


def _sign(cents):
    return "positive" if cents > 0 else "negative" if cents < 0 else "zero"


def possible_duplicates(con):
    """Same institution and account name under two keys, where one of them is missing from
    the newest usable pull. Looks like a re-linked account (spec: don't auto-merge)."""
    # "Newest" means the newest full-account pull. A follow-up lists only one account,
    # so every other account would look missing from it.
    (newest,) = con.execute("SELECT pull_id FROM pulls WHERE ok=1 AND kind != 'followup' "
                            "ORDER BY window_end DESC, pulled_at DESC, pull_id DESC LIMIT 1").fetchone() or (None,)
    missing = ("NOT EXISTS (SELECT 1 FROM balances x WHERE x.account_key = {0}.account_key AND x.pull_id = ?)")
    return con.execute(
        "SELECT c.name, a.name, a.account_key, b.account_key FROM accounts a "
        "JOIN accounts b ON a.account_key < b.account_key "
        "JOIN connections c ON c.conn_id = a.conn_id JOIN connections d ON d.conn_id = b.conn_id "
        "WHERE c.name = d.name AND a.name = b.name "
        f"AND ({missing.format('a')} OR {missing.format('b')})", (newest, newest)).fetchall()


def account_rows(con, kinds):
    rows = []
    for key, conn_id, acc_id, name, last_seen in con.execute(
            "SELECT account_key, conn_id, account_id, name, last_seen_pull FROM accounts ORDER BY account_key"):
        inst = (con.execute("SELECT name FROM connections WHERE conn_id=?", (conn_id,)).fetchone() or ("?",))[0]
        bal, avail, bdate = con.execute(
            "SELECT balance_cents, available_cents, balance_date FROM balances "
            "WHERE account_key=? AND pull_id=?", (key, last_seen)).fetchone()
        pos, neg, pend, oldest, newest = con.execute(
            "SELECT SUM(amount_cents > 0), SUM(amount_cents < 0), SUM(pending), "
            "MIN(posted_date), MAX(posted_date) FROM transactions WHERE account_key=?", (key,)).fetchone()
        errs = [r[0] for r in con.execute(
            "SELECT code FROM pull_errors WHERE pull_id=? AND "
            "((conn_id=? AND (account_id='' OR account_id=?)) OR (conn_id='' AND account_id=?))",
            (last_seen, conn_id, acc_id, acc_id))]
        rows.append({"key": key, "inst": inst, "name": name, "kind": kinds.get(key, ""),
                     "avail": avail is not None, "pending": pend or 0, "bal_sign": _sign(bal),
                     "pos": pos or 0, "neg": neg or 0, "oldest": oldest, "newest": newest,
                     "bal_age_h": None if not bdate else round((time.time() - bdate) / 3600), "errors": errs})
    return rows


def main():
    sys.stdout.reconfigure(encoding="utf-8")  # account names can hold non-ASCII; don't garble a pipe or clip
    if not config.DB_PATH.exists():
        print("No hub.sqlite yet. Run pull.py first.")
        return 1
    con = sqlite3.connect(f"file:{config.DB_PATH}?mode=ro", uri=True)
    settings = registry.account_settings(config.load())
    rows = account_rows(con, {k: v["kind"] for k, v in settings.items()})
    pulls, files = con.execute("SELECT COUNT(*), SUM(ok) FROM pulls").fetchone()
    print(f"Finance Hub first-pull report: {len(rows)} accounts, {pulls} pulls ({files or 0} usable)")
    # Errors that name no account or connection are notices about the request itself,
    # so they are shown once here instead of under every account.
    notes = con.execute("SELECT code, COUNT(*) FROM pull_errors WHERE conn_id='' AND account_id='' "
                        "GROUP BY code ORDER BY code").fetchall()
    known = [f"{c} x{n}" for c, n in notes if c in KNOWN_NOTICES]
    print("Notices not tied to any account: " + (", ".join(known) or "none"))
    for c, n in notes:
        if c not in KNOWN_NOTICES:  # these spoiled every account in their pulls
            print(f"UNKNOWN ERROR CODE, REVIEW: {c} x{n}")
    hidden = [r for r in rows if registry.status(settings, r["key"]) == "excluded"]
    rows = [r for r in rows if registry.status(settings, r["key"]) != "excluded"]
    print(f"Excluded accounts (status in config.toml): {len(hidden)}\n")
    for r in rows:
        print(f"{r['inst']} / {r['name']}   [{r['key']}]   kind: {r['kind'] or '(not set)'}"
              f"   status: {registry.status(settings, r['key'])}")
        print(f"  available balance sent: {_yn(r['avail'])}   pending rows: {_yn(r['pending'])} ({r['pending']})")
        print(f"  balance sign: {r['bal_sign']}   transactions: {r['pos']} positive, {r['neg']} negative")
        print(f"  history: {r['oldest'] or 'none'} to {r['newest'] or 'none'}   balance age: {r['bal_age_h']} h")
        print(f"  errors: {', '.join(r['errors']) or 'none'}\n")
    for inst, name, k1, k2 in possible_duplicates(con):
        print(f"POSSIBLE DUPLICATE: {inst} / {name}: {k1} and {k2}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
