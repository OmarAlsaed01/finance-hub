import sqlite3
import tempfile
import unittest
from pathlib import Path

import raw_store
import rebuild
import report
import windows
from tests.fixtures import DAY, T0, acct, response, txn


class ReportTest(unittest.TestCase):
    def setUp(self):
        self._d = tempfile.TemporaryDirectory()
        self.addCleanup(self._d.cleanup)
        self.raw = Path(self._d.name) / "raw"
        self.db = Path(self._d.name) / "hub.sqlite"

    def save(self, body, at, kind="main", accounts=None):
        raw_store.save(self.raw, at, at - windows.WINDOW, at, kind, accounts, 200, body)

    def con(self):
        rebuild.rebuild(self.raw, self.db)
        con = sqlite3.connect(self.db)
        self.addCleanup(con.close)  # runs before the temp folder is deleted (Windows locks open files)
        return con

    def test_rows_answer_the_spec_questions_and_hold_no_description_text(self):
        self.save(response([acct("a", conn="c1", avail="90.00", txns=[
            txn("t1", "-5.00", T0 - 3 * DAY, desc="SECRET MERCHANT TEXT"),
            txn("t2", "20.00", T0 - 2 * DAY), txn("p", "-1.00", 0, pending=True)]),
            acct("b", conn="c2", name="Fake Card")]), T0)
        rows = report.account_rows(self.con(), {"c1/a": "checking"})
        a, b = rows
        self.assertEqual((a["kind"], a["avail"], a["pending"], a["pos"], a["neg"]), ("checking", True, 1, 1, 2))
        self.assertFalse(b["avail"])
        self.assertEqual(b["kind"], "")
        self.assertIsNotNone(a["oldest"])
        self.assertNotIn("SECRET MERCHANT TEXT", str(rows))

    def test_errors_for_the_connection_show_per_account(self):
        err = [{"code": "con.auth", "msg": "m", "conn_id": "c2"}]
        self.save(response([acct("a", conn="c1"), acct("b", conn="c2")], errlist=err), T0)
        a, b = report.account_rows(self.con(), {})
        self.assertEqual((a["errors"], b["errors"]), ([], ["con.auth"]))

    def test_possible_duplicate_flags_relinked_account(self):
        # Same institution name and account name under a new key; the old key is gone.
        self.save(response([acct("a-old", conn="c1", name="Fake Checking")]), T0)
        newer = response([acct("a-new", conn="c1", name="Fake Checking")])
        self.save(newer, T0 + DAY)
        dups = report.possible_duplicates(self.con())
        self.assertEqual([(d[2], d[3]) for d in dups], [("c1/a-new", "c1/a-old")])

    def test_newest_pull_being_a_followup_does_not_cause_false_duplicates(self):
        # Two accounts share an institution and a name. Both are in the newest MAIN pull,
        # then a follow-up for one of them becomes the newest pull overall.
        two = [acct("a", conn="c1", name="Fake Checking"), acct("b", conn="c1", name="Fake Checking")]
        self.save(response(two), T0)
        self.save(response([acct("b", conn="c1", name="Fake Checking")]), T0 + DAY, kind="followup", accounts=["b"])
        self.assertEqual(report.possible_duplicates(self.con()), [])

    def test_pulls_table_keeps_request_kind_and_account_filter(self):
        self.save(response([acct("a", conn="c1")]), T0)
        self.save(response([acct("a", conn="c1")]), T0 + 1, kind="followup", accounts=["a"])
        self.assertEqual(self.con().execute("SELECT kind, account_filter FROM pulls ORDER BY pulled_at").fetchall(),
                         [("main", ""), ("followup", "a")])

    def test_unscoped_notice_is_not_listed_under_any_account(self):
        notice = [{"code": "gen.api", "msg": "range too long"}]
        self.save(response([acct("a", conn="c1")], errlist=notice), T0)
        con = self.con()
        self.assertEqual(report.account_rows(con, {})[0]["errors"], [])
        self.assertEqual(con.execute("SELECT code FROM pull_errors WHERE conn_id='' AND account_id=''").fetchall(),
                         [("gen.api",)])

    def test_two_distinct_accounts_are_not_duplicates(self):
        self.save(response([acct("a", conn="c1", name="Fake Checking"),
                            acct("b", conn="c1", name="Fake Savings")]), T0)
        self.assertEqual(report.possible_duplicates(self.con()), [])


if __name__ == "__main__":
    unittest.main()
