import sqlite3
import tempfile
import unittest
from pathlib import Path

import raw_store
import rebuild
import windows
from tests.fixtures import DAY, T0, acct, response, txn


class RebuildCase(unittest.TestCase):
    def setUp(self):
        self._d = tempfile.TemporaryDirectory()
        self.addCleanup(self._d.cleanup)
        self.raw = Path(self._d.name) / "raw"
        self.db = Path(self._d.name) / "hub.sqlite"

    def save(self, body, at=T0, kind="main", status=200, start=None, end=None, accounts=None):
        end = end or at
        start = start or end - windows.WINDOW
        return raw_store.save(self.raw, at, start, end, kind, accounts, status, body)

    def q(self, sql, *args):
        rebuild.rebuild(self.raw, self.db)
        con = sqlite3.connect(self.db)
        try:
            return con.execute(sql, args).fetchall()
        finally:
            con.close()

    def txn_ids(self):
        return sorted(r[0] for r in self.q("SELECT txn_id FROM transactions"))


class OrderingAndGoodPull(RebuildCase):
    def test_backfill_older_windows_do_not_delete_pending(self):
        # The spec-3.3 problem: backfill windows are fetched AFTER the current one,
        # but cover older time. They must not become the "newest good pull".
        main = self.save(response([acct("a", txns=[txn("p1", "-5.00", 0, pending=True)])]), at=T0)
        for i in (1, 2):
            end = T0 - i * windows.WINDOW
            self.save(response([acct("a")]), at=T0 + i, kind="backfill", end=end)
        self.assertEqual(self.txn_ids(), ["p1"])
        self.assertEqual(self.q("SELECT last_good_pull FROM accounts")[0][0], main)

    def test_followup_for_one_account_is_not_a_good_pull_for_another(self):
        self.save(response([acct("a", conn="c1", txns=[txn("pa", "-1.00", 0, pending=True)]),
                            acct("b", conn="c2", txns=[txn("pb", "-2.00", 0, pending=True)])]), at=T0)
        self.save(response([acct("b", conn="c2")]), at=T0 + 60, kind="followup", accounts=["b"])
        self.assertEqual(self.txn_ids(), ["pa"])  # b's pending is gone, a's is untouched
        good = dict(self.q("SELECT account_key, last_good_pull FROM accounts"))
        self.assertNotEqual(good["c1/a"], good["c2/b"])

    def test_connection_error_makes_only_that_connections_accounts_not_good(self):
        p1 = self.save(response([acct("a", conn="c1"), acct("b", conn="c2")]), at=T0)
        err = [{"code": "con.auth", "msg": "login needed", "conn_id": "c2"}]
        p2 = self.save(response([acct("a", conn="c1"), acct("b", conn="c2")], errlist=err), at=T0 + DAY)
        good = dict(self.q("SELECT account_key, last_good_pull FROM accounts"))
        self.assertEqual(good, {"c1/a": p2, "c2/b": p1})
        flags = dict(self.q("SELECT account_key, good FROM balances WHERE pull_id=?", p2))
        self.assertEqual(flags, {"c1/a": 1, "c2/b": 0})

    def test_account_level_and_global_errors(self):
        acc_err = [{"code": "act.missingdata", "msg": "m", "conn_id": "c1", "account_id": "a"}]
        self.save(response([acct("a", conn="c1"), acct("b", conn="c1")], errlist=acc_err), at=T0)
        self.assertEqual(dict(self.q("SELECT account_key, good FROM balances")), {"c1/a": 0, "c1/b": 1})

    def test_unscoped_warning_is_recorded_but_does_not_spoil_accounts(self):
        # Real SimpleFIN sends an unscoped gen.api warning when a window exceeds 45 days.
        warn = [{"code": "gen.api", "msg": "Requested date range exceeds recommended range"}]
        self.save(response([acct("a", conn="c1"), acct("b", conn="c2")], errlist=warn), at=T0)
        self.assertEqual(self.q("SELECT good FROM balances"), [(1,), (1,)])
        self.assertEqual(self.q("SELECT code, conn_id, account_id FROM pull_errors"), [("gen.api", "", "")])

    def test_unknown_unscoped_code_spoils_every_account(self):
        p1 = self.save(response([acct("a", conn="c1"), acct("b", conn="c2")]), at=T0)
        weird = [{"code": "gen.something", "msg": "unknown"}]
        self.save(response([acct("a", conn="c1"), acct("b", conn="c2")], errlist=weird), at=T0 + DAY)
        self.assertEqual(dict(self.q("SELECT account_key, last_good_pull FROM accounts")),
                         {"c1/a": p1, "c2/b": p1})


class PendingRule(RebuildCase):
    def test_same_id_posts_row_is_updated_not_duplicated(self):
        self.save(response([acct("a", txns=[txn("t1", "-9.99", 0, pending=True)])]), at=T0)
        self.save(response([acct("a", txns=[txn("t1", "-9.99", T0 + 100)])]), at=T0 + DAY)
        rows = self.q("SELECT txn_id, pending, posted_date FROM transactions")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][1], 0)
        self.assertIsNotNone(rows[0][2])

    def test_new_id_after_posting_removes_stale_pending(self):
        self.save(response([acct("a", txns=[txn("p1", "-9.99", 0, pending=True)])]), at=T0)
        self.save(response([acct("a", txns=[txn("r1", "-9.99", T0 + 100)])]), at=T0 + DAY)
        self.assertEqual(self.txn_ids(), ["r1"])

    def test_account_missing_from_a_pull_keeps_its_pending_rows(self):
        self.save(response([acct("a", conn="c1", txns=[txn("pa", "-1.00", 0, pending=True)]),
                            acct("b", conn="c2", txns=[txn("pb", "-2.00", 0, pending=True)])]), at=T0)
        err = [{"code": "con.auth", "msg": "m", "conn_id": "c2"}]
        self.save(response([acct("a", conn="c1")], errlist=err), at=T0 + DAY)
        self.assertEqual(self.txn_ids(), ["pb"])  # a's pending vanished; b had no new good pull to judge it

    def test_account_with_error_and_empty_list_keeps_pending(self):
        self.save(response([acct("b", conn="c2", txns=[txn("pb", "-2.00", 0, pending=True)])]), at=T0)
        err = [{"code": "con.auth", "msg": "m", "conn_id": "c2"}]
        self.save(response([acct("b", conn="c2")], errlist=err), at=T0 + DAY)
        self.assertEqual(self.txn_ids(), ["pb"])

    def test_posted_rows_survive_falling_out_of_the_window(self):
        self.save(response([acct("a", txns=[txn("old", "-3.00", T0 - 80 * DAY)])]), at=T0)
        self.save(response([acct("a")]), at=T0 + 30 * DAY)
        self.assertEqual(self.txn_ids(), ["old"])


class ValuesAndKeys(RebuildCase):
    def test_same_txn_id_in_two_accounts_is_not_merged(self):
        self.save(response([acct("a", conn="c1", txns=[txn("t1", "-1.00", T0)]),
                            acct("a", conn="c2", txns=[txn("t1", "-2.00", T0)])]))
        self.assertEqual(self.q("SELECT account_key, amount_cents FROM transactions ORDER BY 1"),
                         [("c1/a", -100), ("c2/a", -200)])

    def test_amounts_are_exact_integer_cents_and_signs_kept(self):
        self.save(response([acct("a", balance="1234567.89", avail="0.10",
                                 txns=[txn("t1", "-12.30", T0), txn("t2", "0.07", T0)])]))
        self.assertEqual(self.q("SELECT balance_cents, available_cents FROM balances"), [(123456789, 10)])
        self.assertEqual(self.q("SELECT amount_cents FROM transactions ORDER BY txn_id"), [(-1230,), (7,)])

    def test_holdings_keep_symbol_and_shares_only_and_skip_bad_rows(self):
        a = acct("a")
        a["holdings"] = [{"symbol": "FAKE", "shares": "12.50", "description": "IGNORED"},
                         {"symbol": "BAD", "shares": "lots"}, {"symbol": "NONE"}]
        self.save(response([a]))
        self.assertEqual(self.q("SELECT account_key, symbol, shares FROM holdings"), [("conn-1/a", "FAKE", "12.50")])

    def test_missing_available_balance_is_null(self):
        self.save(response([acct("a")]))
        self.assertEqual(self.q("SELECT available_cents FROM balances"), [(None,)])

    def test_descriptions_are_cleaned_and_raw_text_not_stored(self):
        self.save(response([acct("a", txns=[txn("t1", "-1.00", T0, desc="FA​KE‮  SHOP\n")])]))
        self.assertEqual(self.q("SELECT description_clean FROM transactions"), [("FAKE SHOP",)])

    def test_pending_flag_or_posted_zero_means_pending(self):
        self.save(response([acct("a", txns=[txn("t1", "-1.00", 0), txn("t2", "-1.00", T0)])]))
        self.assertEqual(self.q("SELECT txn_id, pending, posted_date IS NULL FROM transactions ORDER BY 1"),
                         [("t1", 1, 1), ("t2", 0, 0)])

    def test_non_200_and_bad_json_are_recorded_not_parsed(self):
        self.save(b"nope", at=T0, status=500)
        self.save(b"{not json", at=T0 + 1)
        self.assertEqual(self.q("SELECT http_status, ok FROM pulls ORDER BY pulled_at"), [(500, 0), (200, 0)])
        self.assertEqual(self.q("SELECT COUNT(*) FROM accounts"), [(0,)])


class Determinism(RebuildCase):
    def fill(self):
        self.save(response([acct("a", conn="c1", txns=[txn("t1", "-1.00", T0), txn("p", "-2.00", 0, pending=True)]),
                            acct("b", conn="c2", txns=[txn("t1", "5.00", T0)])]), at=T0)
        err = [{"code": "con.auth", "msg": "m", "conn_id": "c2"}]
        self.save(response([acct("a", conn="c1", txns=[txn("t2", "-3.00", T0 + DAY)])], errlist=err), at=T0 + DAY)
        self.save(response([acct("b", conn="c2")]), at=T0 + 5, kind="backfill", end=T0 - windows.WINDOW)
        self.save(b"boom", at=T0 + 9, status=503)

    def test_two_builds_are_identical_and_check_passes(self):
        self.fill()
        rebuild.rebuild(self.raw, self.db)
        other = Path(self._d.name) / "other.sqlite"
        rebuild.build(self.raw, other)
        self.assertEqual(rebuild._dump(self.db), rebuild._dump(other))
        self.assertTrue(rebuild.check(self.raw, self.db))

    def test_check_fails_if_database_was_edited_by_hand(self):
        self.fill()
        rebuild.rebuild(self.raw, self.db)
        con = sqlite3.connect(self.db)
        con.execute("UPDATE transactions SET amount_cents = amount_cents + 1 WHERE txn_id='t2'")
        con.commit()
        con.close()
        self.assertFalse(rebuild.check(self.raw, self.db))

    def test_check_fails_when_no_database(self):
        self.assertFalse(rebuild.check(self.raw, self.db))


if __name__ == "__main__":
    unittest.main()
