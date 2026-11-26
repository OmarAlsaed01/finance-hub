"""Paths and settings. Every other file imports locations from here.

config.toml is optional: if it is missing, the defaults below apply.
config.toml is git-ignored; config.example.toml shows the shape.
"""
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RAW_DIR = ROOT / "raw"
DB_PATH = ROOT / "hub.sqlite"
LOG_DIR = ROOT / "logs"
SECRET_PATH = ROOT / "secret.dpapi"
CONFIG_PATH = ROOT / "config.toml"

DEFAULTS = {
    # Hard stop on requests per local day. SimpleFIN allows about 24;
    # we stay far below so a bug can never get the token disabled.
    "max_requests_per_day": 8,
    # `pull.py --if-stale` pulls only if the last good pull is older than this.
    "stale_hours": 20,
    # Where backup.py copies raw/ and config.toml. Empty means "not set up".
    "backup_dir": "",
    # account_key ("conn_id/account_id") -> kind ("checking", "card", ...).
    "kinds": {},      # older shape, still read by registry.py
    # account_key -> {kind, status}; see registry.py.
    "accounts": {},
}


def load(path=CONFIG_PATH):
    cfg = dict(DEFAULTS)
    if Path(path).exists():
        with open(path, "rb") as f:
            cfg.update(tomllib.load(f))
    return cfg
