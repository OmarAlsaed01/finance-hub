"""Per-account settings from config.toml: what an account is (kind) and how to treat it (status).

  [accounts."conn_id/account_id"]
  kind = "hsa"            # free text: checking, card, hsa, 401k, ...
  status = "dormant"      # active (default) | dormant | excluded

active:   shown and counted in totals.
dormant:  known but unused (for example an HSA kept as a future rollover target).
          Hidden from totals; health flags it if its balance is ever non-zero.
excluded: hidden everywhere and gets no backfill follow-ups. Its data is still saved in raw/.

Optional per account:
  dormant_flag = "nonzero"         (default) health flags a dormant account with any balance
  dormant_flag = "zero_or_shares"  flag only if the balance goes to $0 or the share count changes
                                   (for unvested RSUs, whose value moves with the stock price)
  label = "..."                    shown next to the account in hub.py summary
  vested_pct = "0.85"              share of the balance that is vested (e.g. a 401k with an
                                   unvested employer match); summary shows vested_balance

Like kind, status lives in config, not in the database: hub.sqlite stays a function of raw/.
"""
from decimal import Decimal, InvalidOperation

STATUSES = ("active", "dormant", "excluded")
DORMANT_FLAGS = ("nonzero", "zero_or_shares")


def account_settings(cfg) -> dict:
    """account_key -> {"kind": ..., "status": ...} for every account named in config."""
    out = {}
    # The older [kinds] table is still read; kind = "ignore" there means excluded.
    for key, kind in (cfg.get("kinds") or {}).items():
        out[key] = {"kind": "" if kind == "ignore" else kind,
                    "status": "excluded" if kind == "ignore" else "active"}
    for key, s in (cfg.get("accounts") or {}).items():
        status = s.get("status", "active")
        if status not in STATUSES:
            raise ValueError(f"config.toml: unknown status {status!r}; use one of {', '.join(STATUSES)}")
        flag = s.get("dormant_flag", "nonzero")
        if flag not in DORMANT_FLAGS:
            raise ValueError(f"config.toml: unknown dormant_flag {flag!r}; use one of {', '.join(DORMANT_FLAGS)}")
        pct = None
        if s.get("vested_pct") not in (None, ""):
            try:
                pct = Decimal(str(s["vested_pct"]))
            except InvalidOperation:
                pct = Decimal(-1)
            if not Decimal(0) <= pct <= Decimal(1):
                raise ValueError(f"config.toml: vested_pct for {key} must be between 0 and 1")
        out[key] = {"kind": s.get("kind", ""), "status": status, "dormant_flag": flag,
                    "label": s.get("label", ""), "vested_pct": pct}
    return out


def kind(settings, key) -> str:
    return settings.get(key, {}).get("kind", "")


def status(settings, key) -> str:
    return settings.get(key, {}).get("status", "active")


def dormant_flag(settings, key) -> str:
    return settings.get(key, {}).get("dormant_flag", "nonzero")


def label(settings, key) -> str:
    return settings.get(key, {}).get("label", "")


def vested_pct(settings, key):
    """Decimal share vested, or None when not set."""
    return settings.get(key, {}).get("vested_pct")


def in_totals(settings, key) -> bool:
    """Only active accounts count toward totals (part 1b tools will use this)."""
    return status(settings, key) == "active"
