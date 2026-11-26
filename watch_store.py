"""Watch items added and dismissed through watchlist.py: watch_log.csv (git-ignored, append-only).

watch.toml stays Omar's hand file and code never writes it: the standard library has no TOML
writer, and rewriting his file could lose his comments (design part B, 2026-11-26). Each log
row is an `add` (id w-<n>) or a `dismiss` (`target` = the id it drops). Nothing is edited or
deleted: a change is a dismiss plus a new add.

Every watch item has a stable id, so any of them can be dismissed:
  w-<n>       watch_log.csv adds
  t-<8 hex>   watch.toml items (a hash of watch.item_id)
  c-<8 hex>   autopay items (a hash of card id + last close: that one statement only, so the
              next statement gets a new id and comes back by itself)
Hashing keeps account ids and amounts out of the id strings.
"""
import csv
import hashlib

import config
import watch

LOG_PATH = config.ROOT / "watch_log.csv"
FIELDS = ["id", "action", "date", "account", "amount", "expires", "note", "target", "reason", "source",
          "written_at"]


def read_log(path=None) -> list:
    path = path or LOG_PATH  # looked up at call time, so tests can point it elsewhere
    if not path.exists():
        return []
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def append(row, path=None):
    path = path or LOG_PATH
    new = not path.exists()
    with open(path, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        if new:
            w.writeheader()
        w.writerow({k: row.get(k) or "" for k in FIELDS})


def _hash(text) -> str:
    return hashlib.sha256(str(text).encode("utf-8")).hexdigest()[:8]


def toml_id(it) -> str:
    return "t-" + _hash(watch.item_id(it))


def cycle_id(card_id, last_close) -> str:
    return "c-" + _hash(f"{card_id}|{last_close}")


def dismissed(rows) -> set:
    return {r["target"] for r in rows if r.get("action") == "dismiss" and r.get("target")}


def next_id(rows) -> str:
    nums = [int(r["id"][2:]) for r in rows if r.get("action") == "add" and r.get("id", "")[2:].isdigit()]
    return f"w-{max(nums, default=0) + 1}"


def log_items(rows) -> list:
    """Adds that haven't been dismissed, shaped like watch.toml items."""
    gone, out = dismissed(rows), []
    for r in rows:
        if r.get("action") != "add" or r.get("id") in gone:
            continue
        it = {"id": r["id"], "date": r["date"], "account": r["account"], "note": r.get("note") or "",
              "source": "watch_log"}
        for k in ("amount", "expires"):
            if r.get(k):
                it[k] = r[k]
        out.append(it)
    return out
