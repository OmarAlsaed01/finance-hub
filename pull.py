"""The scheduled job: request data, save the raw response, rebuild the database.

  python pull.py                 daily pull (+ recovery windows, + follow-ups for new accounts)
  python pull.py --if-stale      same, but only if the last good pull is old (logon task)
  python pull.py --backfill      first run: two 45-day windows (SimpleFIN keeps about 90 days)
  python pull.py --dry-run       print the request(s) it would make; send and save nothing
"""
import argparse
import logging
import sys
import time
import traceback
from pathlib import Path

import config
import raw_store
import registry
import rebuild
import secret_store
import simplefin_client
import windows

log = logging.getLogger("finance-hub")


class Puller:
    """Makes requests. The only place that spends the daily request budget."""

    def __init__(self, fetch, raw_dir, cap, clock):
        self.fetch, self.raw_dir, self.cap, self.clock = fetch, raw_dir, cap, clock

    def can_spend(self):
        return raw_store.count_recent(self.raw_dir, int(self.clock())) < self.cap

    def request(self, start, end, kind, accounts=None):
        """One request. Returns (status, pull_id), or None if blocked or offline."""
        if not self.can_spend():
            log.warning("request cap reached; not asking")
            return None
        at = int(self.clock())
        try:
            status, body = self.fetch(start, end, accounts)
        except simplefin_client.ClientError as e:
            log.error("%s request failed: %s", kind, e)  # message never has a URL
            return None
        pull_id = raw_store.save(self.raw_dir, at, start, end, kind, accounts, status, body)
        log.info("%s status=%s window=%s..%s accounts=%d -> %s",
                 kind, status, start, end, len(accounts or []), pull_id)
        return status, pull_id

    def run_all(self, wins, kinds):
        """Request each window in order; stop at the first failure. Returns (ok, first_pull_id)."""
        first = None
        for (start, end), kind in zip(wins, kinds):
            res = self.request(start, end, kind)
            if res is None or res[0] != 200:
                return False, first
            first = first or res[1]
        return True, first


def _fmt(ts):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts))


def run(fetch, raw_dir, db_path, cfg, clock=time.time, backfill=False,
        if_stale=False, dry_run=False, out=print) -> int:
    """Returns an exit code: 0 fine, 1 request failed, 3 request cap reached."""
    if not Path(db_path).exists() and list(Path(raw_dir).glob("*.meta.json")):
        rebuild.rebuild(raw_dir, db_path)
    state = windows.load_state(db_path)
    now = int(clock())
    if if_stale and state.last_ok and now - state.last_ok < cfg["stale_hours"] * 3600:
        out("Last good pull is recent. Nothing to do.")
        return 0
    if backfill:
        wins = list(windows.backfill_windows(now))
        kinds = ["backfill"] * len(wins)
    else:
        # The first window is the daily one; any older ones are recovery after a broken link.
        wins = windows.daily_windows(now, state.last_good, state.oldest_pending)
        kinds = ["main"] + ["backfill"] * (len(wins) - 1)

    if dry_run:
        for (s, e), kind in zip(wins, kinds):
            out(f"WOULD GET {simplefin_client.accounts_query(s, e)}   [{kind}] ({_fmt(s)} to {_fmt(e)})")
        out(f"Requests in the last 24h: {raw_store.count_recent(raw_dir, now)} of {cfg['max_requests_per_day']}.")
        out("Nothing sent, nothing saved. New-account follow-ups depend on the response, so they are not shown.")
        return 0

    puller = Puller(fetch, raw_dir, cfg["max_requests_per_day"], clock)
    if not puller.can_spend():
        log.warning("request cap reached; not asking")
        return 3
    ok, first_id = puller.run_all(wins, kinds)
    if first_id:
        rebuild.rebuild(raw_dir, db_path)
    if not ok:
        return 1

    # An account with no good older-window pull yet (new, or its follow-up failed) gets
    # one follow-up for the older window. Accounts with status "excluded" are skipped.
    # Stop at the first failure so a broken account can't burn the budget.
    seen_in = None if backfill else first_id
    settings = registry.account_settings(cfg)
    needs = [(k, a) for k, a in windows.load_state(db_path, seen_in=seen_in).needs_backfill
             if registry.status(settings, k) != "excluded"]
    for _, account_id in needs:
        start, end = windows.followup_window(int(clock()))
        res = puller.request(start, end, "followup", [account_id])
        if res is None or res[0] != 200:
            break
    if needs:
        rebuild.rebuild(raw_dir, db_path)
    return 0


def _health():
    """Write logs/health.md. A failure here is logged but never fails the pull."""
    try:
        import health
        health.main()
    except Exception as e:
        log.error("health report failed: %s", type(e).__name__)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--backfill", action="store_true")
    ap.add_argument("--if-stale", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    config.LOG_DIR.mkdir(exist_ok=True)
    logging.basicConfig(filename=config.LOG_DIR / "pull.log", level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    out = print if sys.stdout else (lambda *a: None)  # pythonw (scheduled) has no stdout
    try:
        fetch = None
        if not args.dry_run:
            access_url = secret_store.load(config.SECRET_PATH)
            fetch = lambda s, e, a: simplefin_client.fetch_accounts(access_url, s, e, a)
        code = run(fetch, config.RAW_DIR, config.DB_PATH, config.load(), backfill=args.backfill,
                   if_stale=args.if_stale, dry_run=args.dry_run, out=out)
        if not args.dry_run:
            _health()
        return code
    except Exception as e:
        # Class and location only: exception text could carry data we must not log.
        tb = traceback.extract_tb(e.__traceback__)[-1]
        log.error("pull failed: %s at %s:%s", type(e).__name__, Path(tb.filename).name, tb.lineno)
        out(f"Pull failed ({type(e).__name__}). See logs/pull.log.")
        return 4


if __name__ == "__main__":
    sys.exit(main())
