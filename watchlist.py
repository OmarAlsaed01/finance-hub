"""Add and dismiss watch items. The only code that writes watch_log.csv (design part B, 2026-11-26).

  python watchlist.py add <date> <account> --note TEXT [--amount A] [--expires D]
  python watchlist.py dismiss <id> --reason TEXT
  both take: --dry-run (preview, write nothing), --json, --source NAME (default "manual")

add: account is a synced account key, part of its name as summary shows it, or a manual
account id, and must match exactly one. amount is optional and signed like SimpleFIN
(positive = money in); matching still uses its absolute value. date: 7 days back to 400
ahead. expires: default date + 7. An item with the same account, date and amount as an open
one (any source) is not saved: the result names it as duplicate_of. At most 50 open items
from this log, so a loop can't flood the list.
dismiss: takes an id from summary's watch list (w-, t- or c-). Card autopay items (c-) can
only be dismissed, never added here; a dismiss lasts for that one statement.
note and reason: at most 60 characters, cleaned (clean_text.py). Never copy transaction
descriptions into them. Nothing here moves money; it only appends to a local file.
"""
import argparse
import json
import sqlite3
import sys
from datetime import date, datetime, timedelta

import config
import hub
import manual
import manual_model as mm
import registry
import transactions
import watch
import watch_store
from clean_text import clean

BACK_DAYS, AHEAD_DAYS, MAX_TEXT, MAX_OPEN = 7, 400, 60, 50


class UsageError(Exception):
    """A clear message for the caller; nothing was saved."""


def resolve(con, settings, defs, text):
    """(key, name) for exactly one account: a manual id, or a synced key or name part."""
    text = str(text or "").strip()
    if text in defs:
        return text, defs[text].get("name", text)
    if con is None:
        raise UsageError(f"no synced accounts yet; manual ids: {', '.join(defs) or 'none'}")
    try:
        return transactions.find_account(con, settings, text)
    except transactions.LookupError_ as e:
        raise UsageError(f"{e}; or a manual id: {', '.join(defs) or 'none'}") from None


def _text(value, what) -> str:
    out = clean(value)
    if not out or len(out) > MAX_TEXT:
        raise UsageError(f"{what} is required, at most {MAX_TEXT} characters")
    return out


def _abs(amount):
    return None if not amount else abs(mm.money(amount))


def add(a, ctx, today):
    on = mm.day(a.date)
    if not today - timedelta(days=BACK_DAYS) <= on <= today + timedelta(days=AHEAD_DAYS):
        raise UsageError(f"date must be from {today - timedelta(days=BACK_DAYS)} to {today + timedelta(days=AHEAD_DAYS)}")
    expires = mm.day(a.expires) if a.expires else on + timedelta(days=watch.EXPIRY_DAYS)
    if expires < on:
        raise UsageError("expires must not be before date")
    amount = mm.money(a.amount) if a.amount not in (None, "") else None
    if amount == 0:
        raise UsageError("amount must not be 0 (leave it out for a reminder)")
    key, name = ctx["resolve"](a.account)
    note = _text(a.note, "note")
    open_items = [w for w in ctx["watch"] if w["status"] != "missed"]
    for w in open_items:
        if w["date"] == str(on) and _abs(w["amount"]) == _abs(amount) and ctx["key_of"](w["account"]) == key:
            return {"duplicate_of": w["id"], "date": w["date"], "note": w["note"], "source": w["source"],
                    "saved": False}, f"not saved: same account, date and amount as {w['id']}"
    if sum(w["source"] == "watch_log" for w in open_items) >= MAX_OPEN:
        raise UsageError(f"already {MAX_OPEN} open items from watch_log.csv: dismiss some first")
    row = {"id": watch_store.next_id(ctx["rows"]), "action": "add", "date": str(on), "account": key,
           "amount": None if amount is None else str(amount), "expires": str(expires), "note": note}
    return dict(row, account_name=name), f"add {row['id']}: {on} {name} {row['amount'] or '(no amount)'} {note}"


def dismiss(a, ctx):
    target = str(a.id or "").strip()
    if target in watch_store.dismissed(ctx["rows"]):
        raise UsageError(f"{target} is already dismissed")
    item = next((w for w in ctx["watch"] if w["id"] == target), None)
    if item is None:
        raise UsageError(f"no open watch item {target!r}; ids are in summary's watch list")
    row = {"action": "dismiss", "target": target, "reason": _text(a.reason, "reason")}
    shown = {k: item[k] for k in ("date", "account", "amount", "note", "source", "status")}
    return dict(row, item=shown), f"dismiss {target}: {item['date']} {item['account']} {item['note']}"


def run(a, ctx, today):
    """Do one command against ctx (watch list, log rows, account resolver). Returns (result, text)."""
    res, text = add(a, ctx, today) if a.command == "add" else dismiss(a, ctx)
    if "duplicate_of" in res:
        return res, text
    row = {k: v for k, v in res.items() if k in watch_store.FIELDS}
    row.update(source=a.source, written_at=datetime.now().isoformat(timespec="seconds"))
    if not a.dry_run:
        watch_store.append(row)
    res["saved"] = not a.dry_run
    return res, text + ("  (dry run: nothing saved)" if a.dry_run else f"  Saved to {watch_store.LOG_PATH.name}.")


def execute(a, today=None):
    """Load the hub's current state (read-only), then run one command."""
    today = today or date.today()
    con = sqlite3.connect(f"file:{config.DB_PATH}?mode=ro", uri=True) if config.DB_PATH.exists() else None
    try:
        cfg, defs, log, rows = config.load(), manual.load_defs(), manual.read_log(), watch_store.read_log()
        settings = registry.account_settings(cfg)
        found = hub.summary(con, cfg, defs, log, watch.load(config.ROOT / "watch.toml"), today, rows)["watch"]

        def key_of(text):  # a watch.toml account may be a name part; compare resolved keys
            try:
                return resolve(con, settings, defs, text)[0]
            except UsageError:
                return str(text).strip().lower()
        ctx = {"watch": found, "rows": rows, "resolve": lambda t: resolve(con, settings, defs, t), "key_of": key_of}
        return run(a, ctx, today)
    finally:
        if con:
            con.close()


def parser():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)
    p = sub.add_parser("add")
    p.add_argument("date")
    p.add_argument("account")
    p.add_argument("--note", required=True)
    p.add_argument("--amount")
    p.add_argument("--expires")
    d = sub.add_parser("dismiss")
    d.add_argument("id")
    d.add_argument("--reason", required=True)
    for s in (p, d):
        s.add_argument("--dry-run", action="store_true")
        s.add_argument("--json", action="store_true")
        s.add_argument("--source", default="manual", help='who is writing, e.g. "claude-chat"')
    return ap


def main(argv=None) -> int:
    a = parser().parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        result, text = execute(a)
    except (UsageError, ValueError, ArithmeticError) as e:
        msg = "the amount is not a number" if isinstance(e, ArithmeticError) else str(e)
        print(json.dumps({"error": msg}) if a.json else f"error: {msg}")
        return 2
    print(json.dumps(result, indent=1) if a.json else text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
