"""A short markdown health summary after every pull: logs/health.md (git-ignored: real data).

  python health.py        (pull.py also runs it at the end of every run)
"""
import json
import sqlite3
import sys
from datetime import date, timedelta
from decimal import Decimal

import autopay
import config
import manual
import registry
import watch
import watch_store
from parse_response import KNOWN_NOTICES, local_date
from report import possible_duplicates

OUT = config.LOG_DIR / "health.md"
REPORTED = config.LOG_DIR / "watch_reported.json"  # watch items already shown as missed
REKEY_DAYS = 5      # pending->posted re-key: same amount and text within this many days
RECENT_DAYS = 45    # only look for re-keys this far back (the daily window)


def usd(cents) -> str:
    return "?" if cents is None else f"{Decimal(cents).scaleb(-2):,.2f}"


def when(pull_id) -> str:
    """'2026-11-21T07-12-49' -> '2026-11-21 07:12'."""
    return "never" if not pull_id else f"{pull_id[:10]} {pull_id[11:16].replace('-', ':')}"


def run_start(con):
    """When the newest run began: the newest pull that wasn't a follow-up."""
    return con.execute("SELECT MAX(pulled_at) FROM pulls WHERE kind != 'followup'").fetchone()[0] or 0


def accounts(con, settings, since):
    out = ["## Accounts", "",
           "| Account | Status | Last good pull | Balance | Balance date | New | Pending | Posted |",
           "|---|---|---|---:|---|---:|---:|---:|"]
    flags = []
    for key, inst, name, good, seen in con.execute(
            "SELECT a.account_key, c.name, a.name, a.last_good_pull, a.last_seen_pull FROM accounts a "
            "LEFT JOIN connections c ON c.conn_id = a.conn_id ORDER BY c.name, a.name"):
        st = registry.status(settings, key)
        if st == "excluded":
            continue
        bal, bdate = con.execute("SELECT balance_cents, balance_date FROM balances WHERE account_key=? AND pull_id=?",
                                 (key, seen)).fetchone()
        new, pend, posted = con.execute(
            "SELECT SUM(first_seen_pull IN (SELECT pull_id FROM pulls WHERE pulled_at >= ?)), "
            "SUM(pending), SUM(1 - pending) FROM transactions WHERE account_key=?", (since, key)).fetchone()
        out.append(f"| {inst} / {name} | {st} | {when(good)} | {usd(bal)} | {local_date(bdate) or '?'} "
                   f"| {new or 0} | {pend or 0} | {posted or 0} |")
        if st == "dormant":
            flags += watch.dormant_flags(con, registry.dormant_flag(settings, key), key, f"{inst} / {name}", bal)
    return out, flags


def duplicates(con, since, today):
    out = ["## Duplicates", ""]
    for pull_id, key, txn, times in con.execute(
            "SELECT d.pull_id, d.account_key, d.txn_id, d.times FROM response_duplicates d "
            "JOIN pulls p ON p.pull_id = d.pull_id WHERE p.pulled_at >= ?", (since,)):
        out.append(f"- Same id {times}x in one response: {key} / {txn} (pull {when(pull_id)})")
    for name, d, cents, text, id1, id2 in con.execute(
            "SELECT acc.name, COALESCE(a.posted_date, a.transacted_date), a.amount_cents, a.description_clean, "
            "a.txn_id, b.txn_id FROM transactions a JOIN transactions b ON a.account_key = b.account_key "
            "AND a.txn_id < b.txn_id AND a.amount_cents = b.amount_cents AND a.description_clean = b.description_clean "
            "JOIN accounts acc ON acc.account_key = a.account_key "
            "JOIN pulls af ON af.pull_id = a.first_seen_pull JOIN pulls al ON al.pull_id = a.last_seen_pull "
            "JOIN pulls bf ON bf.pull_id = b.first_seen_pull JOIN pulls bl ON bl.pull_id = b.last_seen_pull "
            # Same purchase = same transaction date (+/- 1 day). Without one, posted dates +/- 5.
            "WHERE CASE WHEN a.transacted_date IS NOT NULL AND b.transacted_date IS NOT NULL "
            "THEN ABS(julianday(a.transacted_date) - julianday(b.transacted_date)) <= 1 "
            "ELSE ABS(julianday(COALESCE(a.posted_date, a.transacted_date)) - "
            "julianday(COALESCE(b.posted_date, b.transacted_date))) <= ? END "
            "AND COALESCE(a.posted_date, a.transacted_date) >= ? "
            # A real re-key: one row still pending, or the two ids were never in the same pull
            # (one stopped appearing when the other started). Two identical purchases seen
            # side by side in the same pulls are just two purchases.
            "AND (a.pending + b.pending = 1 OR al.window_end < bf.window_end OR bl.window_end < af.window_end)",
            (REKEY_DAYS, str(today - timedelta(days=RECENT_DAYS)))):
        out.append(f"- Possible re-key (same date range, amount, text; different ids): {name} {d} {usd(cents)} "
                   f"\"{text}\" ({id1} / {id2})")
    for inst, name, k1, k2 in possible_duplicates(con):
        out.append(f"- Possible re-linked account: {inst} / {name} ({k1} and {k2})")
    return out + (["- none"] if len(out) == 2 else [])


def changes(con):
    """Accounts that appeared or disappeared between the two newest daily-style pulls."""
    newest = [r[0] for r in con.execute(
        "SELECT pull_id FROM pulls WHERE ok = 1 AND kind != 'followup' AND pulled_at - window_end < 3600 "
        "ORDER BY window_end DESC, pulled_at DESC LIMIT 2")]
    if len(newest) < 2:
        return ["## Accounts appeared / disappeared", "", "- not enough pulls yet"]
    sets = [{r[0] for r in con.execute("SELECT a.name FROM balances b JOIN accounts a USING (account_key) "
                                       "WHERE b.pull_id = ?", (p,))} for p in newest]
    out = [f"- appeared: {n}" for n in sorted(sets[0] - sets[1])] + \
          [f"- disappeared: {n}" for n in sorted(sets[1] - sets[0])]
    return ["## Accounts appeared / disappeared", ""] + (out or ["- none"])


def errors(con, since):
    out = ["## SimpleFIN errors (this run)", ""]
    for code, conn, acc, msg in con.execute(
            "SELECT e.code, e.conn_id, e.account_id, e.msg FROM pull_errors e "
            "JOIN pulls p ON p.pull_id = e.pull_id WHERE p.pulled_at >= ?", (since,)):
        scope = "account" if acc else "connection" if conn else \
            ("notice" if code in KNOWN_NOTICES else "UNKNOWN ERROR CODE, REVIEW")
        out.append(f"- {code} ({scope}): {msg}")
    return out + (["- none"] if len(out) == 2 else [])


def unlinked(today, defs, log):
    out = ["## Unlinked accounts", ""]
    for acct in defs.values():
        try:
            out.append("- " + manual.describe(acct, log, today))
        except ValueError as e:
            out.append(f"- {acct.get('name', acct['id'])}: {e}")
    return out + (["- none set up (manual.toml)"] if not defs else [])


def build(con, cfg, today, items, reported, defs, log):
    since = run_start(con)
    acc, flags = accounts(con, registry.account_settings(cfg), since)
    watched, reported = watch.lines(con, items, today, reported)
    parts = [f"# Finance Hub health, {today}", ""] + (flags + [""] if flags else []) + acc + [""] + \
        duplicates(con, since, today) + [""] + changes(con) + [""] + errors(con, since) + [""] + \
        unlinked(today, defs, log) + watch.transfer_flags(con, defs, today) + \
        ["", "## Watch list", ""] + (watched or ["- nothing to watch"])
    return "\n".join(parts) + "\n", reported


def main() -> int:
    if not config.DB_PATH.exists():
        return 1
    reported = set(json.loads(REPORTED.read_text())) if REPORTED.exists() else set()
    con = sqlite3.connect(f"file:{config.DB_PATH}?mode=ro", uri=True)
    try:
        cfg, defs, log, today = config.load(), manual.load_defs(), manual.read_log(), date.today()
        toml, rows = watch.load(config.ROOT / "watch.toml"), watch_store.read_log()
        try:  # autopay items are extra: a problem there must not cost the whole health report
            items = autopay.watch_items(con, cfg, defs, log, toml, today, rows)
        except Exception as err:  # noqa: BLE001
            items = autopay.combine(toml, [], rows) + [
                {"date": today, "account": "", "note": f"autopay items failed: {type(err).__name__}"}]
        text, reported = build(con, cfg, today, items, reported, defs, log)
    finally:
        con.close()
    config.LOG_DIR.mkdir(exist_ok=True)
    OUT.write_text(text, encoding="utf-8")
    REPORTED.write_text(json.dumps(sorted(reported)))
    if sys.stdout:
        print(f"Wrote {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
