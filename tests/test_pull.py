"""pull.py against a fake bridge. Nothing here touches the network or the real folders."""
import copy
import sqlite3
import tempfile
import unittest
from pathlib import Path

import config
import pull
import raw_store
import windows
from tests.fixtures import DAY, T0, acct, response, txn

W = windows.WINDOW


class FakeBridge:
    """Stands in for SimpleFIN. Records every request; filters by transaction date like
    the real one appears to (posted date for these fixtures, transacted_at for pending)."""

    def __init__(self, accounts):
        self.accounts = accounts
        self.requests = []          # (start, end, account_filter)
        self.errlist = []
        self.main_errlist = []      # errors only in unfiltered (daily/backfill) responses
        self.fail_followups = False
        self.status = 200

    def fetch(self, start, end, accounts):
        self.requests.append((start, end, list(accounts or [])))
        if self.status != 200 or (accounts and self.fail_followups):
            return (self.status if self.status != 200 else 500), b"error"
        out = []
        for a in copy.deepcopy(self.accounts):
            if accounts and a["id"] not in accounts:
                continue
            a["transactions"] = [t for t in a["transactions"]
                                 if start <= (t["posted"] or t.get("transacted_at", 0)) < end]
            out.append(a)
        return 200, response(out, self.errlist + ([] if accounts else self.main_errlist))


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        self.t += 1  # every call moves time on, so each request gets its own second
        return self.t


class PullCase(unittest.TestCase):
    def setUp(self):
        self._d = tempfile.TemporaryDirectory()
        self.addCleanup(self._d.cleanup)
        self.raw = Path(self._d.name) / "raw"
        self.db = Path(self._d.name) / "hub.sqlite"
        self.cfg = dict(config.DEFAULTS, kinds={})
        self.clock = Clock(T0)

    def go(self, bridge, at=None, **kw):
        if at is not None:
            self.clock.t = at
        return pull.run(bridge.fetch, self.raw, self.db, self.cfg, clock=self.clock,
                        out=lambda *a: None, **kw)

    def metas(self):
        return sorted((m for _, m, _ in raw_store.list_pulls(self.raw)), key=lambda m: m["requested_at"])

    def q(self, sql, *args):
        con = sqlite3.connect(self.db)
        try:
            return con.execute(sql, args).fetchall()
        finally:
            con.close()


class NewAccountBackfill(PullCase):
    def test_new_account_gets_90_days_known_account_gets_the_daily_45(self):
        a = acct("a", conn="c1", txns=[txn("a-old", "-1.00", T0 - 60 * DAY)])
        bridge = FakeBridge([a])
        self.assertEqual(self.go(bridge, backfill=True), 0)
        b = acct("b", conn="c2", name="Fake Card", txns=[txn("b-old", "-9.00", T0 + DAY - 60 * DAY)])
        bridge.accounts.append(b)
        bridge.requests.clear()
        self.assertEqual(self.go(bridge, at=T0 + DAY), 0)

        self.assertEqual(len(bridge.requests), 2)
        (m_start, m_end, m_acc), (f_start, f_end, f_acc) = bridge.requests
        self.assertEqual((m_acc, m_end - m_start), ([], W))     # main: every account, 45 days
        self.assertEqual(f_acc, ["b"])                           # follow-up: only B
        self.assertEqual(f_end - f_start, W)                     # B: the older 45 days...
        self.assertTrue(0 <= f_end - m_start < 60)               # ...with no gap before main's window
        self.assertFalse(any("a" in acc for _, _, acc in bridge.requests))  # A never asked for again
        self.assertEqual([m["kind"] for m in self.metas()], ["backfill", "backfill", "main", "followup"])
        self.assertEqual(self.q("SELECT txn_id FROM transactions WHERE account_key='c2/b'"), [("b-old",)])

    def test_once_covered_the_next_run_is_a_single_request(self):
        bridge = FakeBridge([acct("a", conn="c1")])
        self.go(bridge, backfill=True)
        bridge.accounts.append(acct("b", conn="c2"))
        self.go(bridge, at=T0 + DAY)
        bridge.requests.clear()
        self.go(bridge, at=T0 + 2 * DAY)
        self.assertEqual(len(bridge.requests), 1)

    def test_backfill_is_two_windows_and_needs_no_followups(self):
        bridge = FakeBridge([acct("a", conn="c1"), acct("b", conn="c2")])
        self.go(bridge, backfill=True)
        (s1, e1, _), (s2, e2, _) = bridge.requests
        self.assertEqual((e1 - s1, e2 - s2, e2), (W, W, s1))  # contiguous, each 45 days

    def test_failed_followup_is_retried_on_the_next_run(self):
        bridge = FakeBridge([acct("a", conn="c1")])
        self.go(bridge, backfill=True)
        bridge.accounts.append(acct("b", conn="c2"))
        bridge.fail_followups = True
        self.go(bridge, at=T0 + DAY)
        self.assertEqual(self.metas()[-1]["http_status"], 500)   # the failure was saved too
        bridge.fail_followups = False
        bridge.requests.clear()
        self.go(bridge, at=T0 + 2 * DAY)
        self.assertEqual([r[2] for r in bridge.requests], [[], ["b"]])
        bridge.requests.clear()
        self.go(bridge, at=T0 + 3 * DAY)
        self.assertEqual(len(bridge.requests), 1)

    def test_followups_stop_at_first_failure(self):
        bridge = FakeBridge([acct("a", conn="c1")])
        self.go(bridge, backfill=True)
        bridge.accounts += [acct("b", conn="c2"), acct("c", conn="c3")]
        bridge.fail_followups = True
        bridge.requests.clear()
        self.go(bridge, at=T0 + DAY)
        self.assertEqual(len(bridge.requests), 2)  # main + one failed follow-up, not two

    def test_account_that_vanished_does_not_cost_a_request_every_day(self):
        bridge = FakeBridge([acct("a", conn="c1")])
        self.go(bridge, backfill=True)
        bridge.accounts.append(acct("b", conn="c2"))
        bridge.fail_followups = True
        self.go(bridge, at=T0 + DAY)
        bridge.accounts.pop()                    # B is closed and no longer returned
        bridge.fail_followups = False
        bridge.requests.clear()
        self.go(bridge, at=T0 + 2 * DAY)
        self.assertEqual(len(bridge.requests), 1)

    def test_backfilled_only_when_both_halves_are_good(self):
        bridge = FakeBridge([acct("a", conn="c1")])
        self.go(bridge, backfill=True)
        bridge.accounts.append(acct("b", conn="c2"))
        bridge.main_errlist = [{"code": "act.missingdata", "msg": "m", "conn_id": "c2", "account_id": "b"}]
        self.go(bridge, at=T0 + DAY)                 # B errors in the daily pull; follow-up is good
        self.assertIn(("c2/b", "b"), windows.load_state(self.db).needs_backfill)
        bridge.requests.clear()
        self.go(bridge, at=T0 + 2 * DAY)             # daily still errors for B: follow-up retried
        self.assertEqual([r[2] for r in bridge.requests], [[], ["b"]])
        bridge.main_errlist = []
        bridge.requests.clear()
        self.go(bridge, at=T0 + 3 * DAY)             # daily good for B: both halves now good
        self.assertEqual(len(bridge.requests), 1)
        self.assertEqual(windows.load_state(self.db).needs_backfill, [])

    def test_ignored_account_gets_no_followup(self):
        bridge = FakeBridge([acct("a", conn="c1")])
        self.go(bridge, backfill=True)
        bridge.accounts.append(acct("b", conn="c2"))
        self.cfg["kinds"] = {"c2/b": "ignore"}
        bridge.requests.clear()
        self.go(bridge, at=T0 + DAY)
        self.assertEqual(len(bridge.requests), 1)

    def test_known_notice_does_not_trigger_extra_requests(self):
        bridge = FakeBridge([acct("a", conn="c1")])
        bridge.errlist = [{"code": "gen.api", "msg": "range notice"}]
        self.go(bridge, backfill=True)
        bridge.requests.clear()
        self.go(bridge, at=T0 + DAY)
        self.assertEqual(len(bridge.requests), 1)


class RecoveryAfterBrokenLink(PullCase):
    def test_short_breakage_stays_one_request_long_breakage_adds_an_older_window(self):
        bridge = FakeBridge([acct("a", conn="c1"), acct("b", conn="c2")])
        self.go(bridge, backfill=True)
        bridge.errlist = [{"code": "con.auth", "msg": "login needed", "conn_id": "c1"}]
        bridge.requests.clear()
        self.go(bridge, at=T0 + 10 * DAY)       # A's last good is 10 days old: 45 days covers it
        self.assertEqual(len(bridge.requests), 1)
        bridge.requests.clear()
        self.go(bridge, at=T0 + 44 * DAY)       # last good minus 5 days is now outside 45 days
        (s1, e1, _), (s2, e2, _) = bridge.requests
        self.assertEqual((e1 - s1, e2, e2 - s2), (W, s1, W))
        self.assertEqual(self.metas()[-1]["kind"], "backfill")

    def test_recovery_never_reaches_past_90_days(self):
        bridge = FakeBridge([acct("a", conn="c1")])
        self.go(bridge, backfill=True)
        bridge.errlist = [{"code": "con.auth", "msg": "m", "conn_id": "c1"}]
        bridge.requests.clear()
        self.go(bridge, at=T0 + 300 * DAY)
        self.assertEqual(len(bridge.requests), 2)
        self.assertGreaterEqual(min(s for s, _, _ in bridge.requests), T0 + 300 * DAY - 2 * W)


class BudgetAndModes(PullCase):
    def test_rolling_24h_cap_blocks_then_releases(self):
        self.cfg["max_requests_per_day"] = 3
        bridge = FakeBridge([acct("a", conn="c1")])
        self.go(bridge, backfill=True, at=T0)    # 2 requests
        self.go(bridge, at=T0 + 600)             # 3rd
        bridge.requests.clear()
        self.assertEqual(self.go(bridge, at=T0 + 1200), 3)
        self.assertEqual(bridge.requests, [])
        self.assertEqual(self.go(bridge, at=T0 + 24 * 3600 + 100), 0)
        self.assertEqual(len(bridge.requests), 1)

    def test_cap_counts_failed_requests_too(self):
        self.cfg["max_requests_per_day"] = 1
        bridge = FakeBridge([acct("a", conn="c1")])
        bridge.status = 503
        self.assertEqual(self.go(bridge, at=T0), 1)
        self.assertEqual(self.go(bridge, at=T0 + 60), 3)
        self.assertEqual(len(bridge.requests), 1)

    def test_non_200_main_is_saved_and_skips_followups(self):
        bridge = FakeBridge([acct("a", conn="c1")])
        bridge.status = 500
        self.assertEqual(self.go(bridge), 1)
        self.assertEqual([m["http_status"] for m in self.metas()], [500])
        self.assertEqual(len(bridge.requests), 1)

    def test_if_stale_skips_recent_and_runs_when_old(self):
        bridge = FakeBridge([acct("a", conn="c1")])
        self.go(bridge, backfill=True, at=T0)
        bridge.requests.clear()
        self.go(bridge, at=T0 + 3600, if_stale=True)
        self.assertEqual(bridge.requests, [])
        self.go(bridge, at=T0 + 21 * 3600, if_stale=True)
        self.assertEqual(len(bridge.requests), 1)

    def test_dry_run_sends_and_saves_nothing_and_prints_no_secrets(self):
        out = []
        code = pull.run(None, self.raw, self.db, self.cfg, clock=self.clock, dry_run=True, out=out.append)
        self.assertEqual(code, 0)
        self.assertFalse(self.raw.exists())
        text = "\n".join(out)
        self.assertIn("WOULD GET /accounts?", text)
        self.assertNotIn("@", text)
        self.assertNotIn("Authorization", text)

    def test_backfill_keeps_pending_rows_from_the_current_window(self):
        txns = [txn("p1", "-4.00", 0, pending=True, transacted=T0 - DAY),
                txn("old", "-1.00", T0 - 60 * DAY)]
        bridge = FakeBridge([acct("a", conn="c1", txns=txns)])
        self.go(bridge, backfill=True)
        self.assertEqual(sorted(r[0] for r in self.q("SELECT txn_id FROM transactions")), ["old", "p1"])

    def test_meta_records_kind_and_account_filter(self):
        bridge = FakeBridge([acct("a", conn="c1")])
        self.go(bridge, backfill=True)
        bridge.accounts.append(acct("b", conn="c2"))
        self.go(bridge, at=T0 + DAY)
        self.assertEqual([(m["kind"], m["accounts"]) for m in self.metas()],
                         [("backfill", []), ("backfill", []), ("main", []), ("followup", ["b"])])


if __name__ == "__main__":
    unittest.main()
