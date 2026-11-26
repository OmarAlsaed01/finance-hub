"""Delete and rebuild hub.sqlite from every file in raw/. The ONLY writer of the database.

Usage:  python rebuild.py            rebuild hub.sqlite
        python rebuild.py --check    rebuild into a temp file and compare with hub.sqlite
"""
import json
import os
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

import config
import parse_response as pr
import raw_store
from clean_text import clean

SCHEMA = Path(__file__).with_name("schema.sql")


def _load(meta, body_path):
    """The parsed JSON object, or None if the pull failed or the body isn't JSON."""
    if meta["http_status"] != 200:
        return None
    try:
        data = json.loads(body_path.read_bytes())
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _first(prev, key, pull_id):
    return prev[key] if prev else pull_id


def build(raw_dir, out_path):
    out_path = Path(out_path)
    out_path.unlink(missing_ok=True)
    pulls, errors, conns, accts, bals, txns = [], [], {}, {}, {}, {}
    dups = {}  # (pull_id, account_key, txn_id) -> times seen in that one response
    holdings = []  # (pull_id, account_key, symbol, shares): lets health spot a share-count change
    good_seen = {}  # account_key -> txn ids in that account's newest good pull
    files = raw_store.list_pulls(raw_dir)

    for pull_id, meta, body_path in files:  # oldest window first, so later pulls win
        data = _load(meta, body_path)
        pulls.append((pull_id, meta["requested_at"], meta["window_start"], meta["window_end"],
                      meta["http_status"], int(data is not None),
                      meta.get("kind", "main"), ",".join(meta.get("accounts") or [])))
        if data is None:
            continue
        errs = pr.parse_errors(data)
        errors += [(pull_id, e["code"], e["msg"], e["conn_id"], e["account_id"]) for e in errs]
        for c in data.get("connections") or []:
            cid = str(c.get("conn_id") or "")
            conns[cid] = {"conn_id": cid, "name": clean(c.get("name")),
                          "org_id": str(c.get("org_id") or ""), "org_url": str(c.get("org_url") or ""),
                          "first_seen_pull": _first(conns.get(cid), "first_seen_pull", pull_id),
                          "last_seen_pull": pull_id}
        for raw_acct in data.get("accounts") or []:
            a = pr.account_fields(raw_acct)
            key = f"{a['conn_id']}/{a['account_id']}"
            good = not any(pr.error_applies(e, a["conn_id"], a["account_id"]) for e in errs)
            prev = accts.get(key)
            accts[key] = {
                "account_key": key, "conn_id": a["conn_id"], "account_id": a["account_id"],
                "name": a["name"], "currency": a["currency"],
                "first_seen_pull": _first(prev, "first_seen_pull", pull_id), "last_seen_pull": pull_id,
                "last_good_pull": pull_id if good else (prev or {}).get("last_good_pull")}
            bals[key, pull_id] = {"account_key": key, "pull_id": pull_id,
                                  "balance_cents": a["balance_cents"],
                                  "available_cents": a["available_cents"],
                                  "balance_date": a["balance_date"], "good": int(good)}
            holdings += [(pull_id, key, sym, shares) for sym, shares in pr.holdings_fields(raw_acct)]
            seen = set()
            for raw_txn in raw_acct.get("transactions") or []:
                t = pr.txn_fields(raw_txn)
                if t["txn_id"] in seen:  # the key below would collapse it silently
                    k = (pull_id, key, t["txn_id"])
                    dups[k] = dups.get(k, 1) + 1
                seen.add(t["txn_id"])
                prev_t = txns.get((key, t["txn_id"]))
                txns[key, t["txn_id"]] = {
                    "account_key": key, **t,
                    "first_seen_pull": _first(prev_t, "first_seen_pull", pull_id),
                    "last_seen_pull": pull_id}
            if good:
                good_seen[key] = seen

    # Pending rule (spec 3.3): a pending row missing from its own account's newest
    # good pull is gone (it posted under a new id, or was cancelled). Accounts
    # with no good pull keep their pending rows. Posted rows are never deleted.
    for k in [k for k, t in txns.items()
              if t["pending"] and k[0] in good_seen and k[1] not in good_seen[k[0]]]:
        del txns[k]

    con = sqlite3.connect(out_path)
    con.executescript(SCHEMA.read_text(encoding="utf-8"))
    _insert(con, "pulls", [dict(zip(("pull_id", "pulled_at", "window_start", "window_end",
                                     "http_status", "ok", "kind", "account_filter"), p)) for p in pulls])
    _insert(con, "pull_errors", [dict(zip(("pull_id", "code", "msg", "conn_id", "account_id"), e))
                                 for e in errors])
    _insert(con, "response_duplicates", [dict(zip(("pull_id", "account_key", "txn_id", "times"), k + (n,)))
                                         for k, n in dups.items()])
    _insert(con, "holdings", [dict(zip(("pull_id", "account_key", "symbol", "shares"), h)) for h in holdings])
    for table, rows in (("connections", conns), ("accounts", accts),
                        ("balances", bals), ("transactions", txns)):
        _insert(con, table, list(rows.values()))
    _insert(con, "meta", [{"schema_version": 1, "built_at": int(time.time()),
                           "raw_file_count": len(files)}])
    con.commit()
    con.close()


def _insert(con, table, rows):
    if not rows:
        return
    cols = list(rows[0])
    rows = sorted(rows, key=lambda r: tuple(str(r[c]) for c in cols))  # same order every build
    con.executemany(f"INSERT INTO {table} ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                    [tuple(r[c] for c in cols) for r in rows])


def rebuild(raw_dir=config.RAW_DIR, db_path=config.DB_PATH):
    tmp = Path(str(db_path) + ".tmp")
    build(raw_dir, tmp)
    os.replace(tmp, db_path)  # swap in only after a complete build


def _dump(path):
    """Every table except meta, each as a sorted list of rows."""
    con = sqlite3.connect(path)
    out = {}
    for (name,) in con.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"):
        if name != "meta":  # built_at differs every build, by design
            n = len(con.execute(f"PRAGMA table_info({name})").fetchall())
            order = ",".join(str(i) for i in range(1, n + 1))  # every column, so ties can't reorder
            out[name] = con.execute(f"SELECT * FROM {name} ORDER BY {order}").fetchall()
    con.close()
    return out


def check(raw_dir=config.RAW_DIR, db_path=config.DB_PATH) -> bool:
    """True if a fresh build from raw/ matches the database on disk, row for row."""
    if not Path(db_path).exists():
        return False
    with tempfile.TemporaryDirectory() as d:
        fresh = Path(d) / "check.sqlite"
        build(raw_dir, fresh)
        return _dump(fresh) == _dump(db_path)


if __name__ == "__main__":
    if "--check" in sys.argv:
        ok = check()
        print("OK: hub.sqlite matches a fresh rebuild." if ok else "MISMATCH: hub.sqlite differs from a fresh rebuild.")
        sys.exit(0 if ok else 1)
    rebuild()
    print("hub.sqlite rebuilt.")
