"""Where the manual-account data lives: manual.toml (definitions) and manual_log.csv
(append-only history). Both git-ignored. Only manual.py writes the log.
"""
import csv
import tomllib

import config

DEFS_PATH = config.ROOT / "manual.toml"
LOG_PATH = config.ROOT / "manual_log.csv"
FIELDS = ["date", "account", "type", "amount", "not_included", "note", "source"]


def load_defs(path=None) -> dict:
    path = path or DEFS_PATH  # looked up at call time, so tests can point it elsewhere
    if not path.exists():
        return {}
    with open(path, "rb") as f:
        return {a["id"]: a for a in tomllib.load(f).get("account", [])}


def read_log(path=None) -> list:
    path = path or LOG_PATH
    if not path.exists():
        return []
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def append(row, path=None):
    """Append one row. An older file whose header lacks newer columns is rewritten once with
    the full header (every value kept), so columns can never misalign."""
    path = path or LOG_PATH
    if path.exists():
        with open(path, newline="", encoding="utf-8") as f:
            header = next(csv.reader(f), [])
        if header != FIELDS:
            rows = read_log(path)
            with open(path, "w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=FIELDS)
                w.writeheader()
                w.writerows({k: r.get(k) or "" for k in FIELDS} for r in rows)
    new = not path.exists()
    with open(path, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        if new:
            w.writeheader()
        w.writerow({k: row.get(k, "") for k in FIELDS})
