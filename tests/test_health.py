"""health.py and watch.py on invented data in temp folders."""
import json
import sqlite3
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

import health
import raw_store
import rebuild
import watch
import windows
from tests.fixtures import DAY, acct, response, txn
from tests.test_manual_model import ANCHOR, HSA

# Real-world dates so the local-date conversion is easy to reason about.
T = int(datetime(2026, 11, 25, 12, 0).timestamp())
TODAY = date(2026, 11, 25)


class HealthCase(unittest.TestCase):
    def setUp(self):
        self._d = tempfile.TemporaryDirectory()
        self.addCleanup(self._d.cleanup)
        self.raw = Path(self._d.name) / "raw"
        self.db = Path(self._d.name) / "hub.sqlite"

    def save(self, body, at, kind="main", accounts=None):
        raw_store.save(self.raw, at, at - windows.WINDOW, at, kind, accounts, 200, body)

    def con(self):
        rebuild.rebuild(self.raw, self.db)
        c = sqlite3.connect(self.db)
        self.addCleanup(c.close)
        return c

    def build(self, cfg=None, items=(), reported=(), today=TODAY, defs=None, log=None):
        return health.build(self.con(), cfg or {}, today, list(items), set(reported), defs or {}, log or [])


class Sections(HealthCase):
    def test_accounts_table_and_dormant_flag(self):
        self.save(response([acct("a", conn="c1", balance="10.00"), acct("h", conn="c2", name="Fake HSA", balance="5.00"),
                            acct("x", conn="c3", name="Fake Hidden")]), T)
        cfg = {"accounts": {"c2/h": {"status": "dormant"}, "c3/x": {"status": "excluded"}}}
        text, _ = self.build(cfg)
        self.assertIn("Dormant account has a balance", text)
        self.assertIn("| dormant |", text)
        self.assertNotIn("Fake Hidden", text)

    def test_appeared_and_disappeared(self):
        self.save(response([acct("a", conn="c1", name="Fake Old")]), T - DAY)
        self.save(response([acct("b", conn="c2", name="Fake New")]), T)
        text, _ = self.build()
        self.assertIn("appeared: Fake New", text)
        self.assertIn("disappeared: Fake Old", text)

    def test_same_id_twice_in_one_response(self):
        self.save(response([acct("a", conn="c1", txns=[txn("t1", "-1.00", T), txn("t1", "-1.00", T)])]), T)
        text, _ = self.build()
        self.assertIn("Same id 2x in one response", text)

    def test_possible_rekey_same_amount_and_text_different_ids(self):
        self.save(response([acct("a", conn="c1", txns=[
            txn("p1", "-7.00", 0, desc="FAKE SHOP", pending=True, transacted=T - DAY),
            txn("r9", "-7.00", T, desc="FAKE SHOP")])]), T)
        text, _ = self.build()
        self.assertIn("Possible re-key", text)

    def test_posted_row_rekeyed_between_pulls_is_flagged(self):
        self.save(response([acct("a", conn="c1", txns=[txn("old", "-7.00", T - DAY, desc="FAKE SHOP")])]), T - DAY)
        self.save(response([acct("a", conn="c1", txns=[txn("new", "-7.00", T - DAY, desc="FAKE SHOP")])]), T)
        text, _ = self.build()
        self.assertIn("Possible re-key", text)

    def test_two_identical_purchases_in_the_same_pulls_are_not_flagged(self):
        twins = [txn("t1", "-3.50", T - DAY, desc="FAKE CAFE"), txn("t2", "-3.50", T, desc="FAKE CAFE")]
        self.save(response([acct("a", conn="c1", txns=twins)]), T - DAY + 3600)
        self.save(response([acct("a", conn="c1", txns=twins)]), T + 3600)
        text, _ = self.build()
        self.assertNotIn("Possible re-key", text)

    def test_errors_label_known_notice_and_unknown_code(self):
        errs = [{"code": "gen.api", "msg": "range notice"}, {"code": "gen.new", "msg": "something"}]
        self.save(response([acct("a", conn="c1")], errlist=errs), T)
        text, _ = self.build()
        self.assertIn("gen.api (notice)", text)
        self.assertIn("gen.new (UNKNOWN ERROR CODE, REVIEW)", text)

    def test_unlinked_accounts_section(self):
        self.save(response([acct("a", conn="c1")]), T)
        text, _ = self.build(defs={"hsa": HSA}, log=ANCHOR)
        self.assertIn("estimated", text)


def rsu(balance, shares=None):
    a = acct("r", conn="c9", name="Fake RSU", balance=balance)
    if shares is not None:
        a["holdings"] = [{"symbol": "FAKE", "shares": shares, "description": "IGNORED TEXT"}]
    return a


class DormantRules(HealthCase):
    CFG = {"accounts": {"c9/r": {"status": "dormant", "dormant_flag": "zero_or_shares", "label": "unvested"}}}

    def test_value_moving_with_the_stock_is_not_flagged(self):
        self.save(response([rsu("4000.00", "10")]), T - DAY)
        self.save(response([rsu("4100.00", "10")]), T)
        text, _ = self.build(self.CFG)
        self.assertNotIn("Dormant account", text)
        self.assertNotIn("Share count changed", text)

    def test_balance_going_to_zero_is_flagged(self):
        self.save(response([rsu("0.00")]), T)
        self.assertIn("Dormant account went to $0", self.build(self.CFG)[0])

    def test_share_count_change_is_flagged(self):
        self.save(response([rsu("4000.00", "10")]), T - DAY)
        self.save(response([rsu("4500.00", "12.5")]), T)
        self.assertIn("Share count changed", self.build(self.CFG)[0])

    def test_default_rule_still_flags_any_balance(self):
        self.save(response([rsu("1.00")]), T)
        self.assertIn("Dormant account has a balance", self.build({"accounts": {"c9/r": {"status": "dormant"}}})[0])


class TransferDirection(HealthCase):
    def test_money_back_from_the_unlinked_account_is_flagged_outflows_are_not(self):
        self.save(response([acct("a", conn="c1", txns=[
            txn("t1", "-200.00", T, desc="FAKE SAVINGS TRANSFER 123"),
            txn("t2", "75.00", T, desc="FAKE SAVINGS TRANSFER 456"),
            txn("t3", "75.00", T, desc="FAKE CARD PAYMENT")])]), T)
        defs = {"sav": {"id": "sav", "name": "Fake Savings", "transfer_pattern": "fake savings"}}
        flags = watch.transfer_flags(self.con(), defs, TODAY)
        self.assertEqual(len(flags), 1)
        self.assertIn("+75.00", flags[0])
        self.assertIn("Fake Savings", flags[0])


class WatchList(HealthCase):
    def item(self, d, amount="12.34", **kw):
        return dict({"date": d, "account": "Fake Checking", "amount": amount, "note": "autopay"}, **kw)

    def status(self, it, today):
        self.save(response([acct("a", conn="c1", txns=[txn("t", "-12.34", T)])]), T)
        return watch.status(self.con(), it, today)[0]

    def test_seen_when_amount_matches_within_3_days(self):
        self.assertEqual(self.status(self.item(TODAY - timedelta(days=2)), TODAY), "seen")

    def test_pending_inside_the_window_then_not_yet_seen(self):
        it = self.item(TODAY, amount="99.00")
        self.assertEqual(self.status(it, TODAY + timedelta(days=3)), "pending")

    def test_not_yet_seen_after_window(self):
        it = self.item(TODAY, amount="99.00")
        self.assertEqual(self.status(it, TODAY + timedelta(days=4)), "not yet seen")

    def test_missed_is_shown_once_then_dropped(self):
        self.save(response([acct("a", conn="c1")]), T)
        con = self.con()
        it = self.item(TODAY - timedelta(days=10), amount="99.00")  # expired 3 days ago
        first, reported = watch.lines(con, [it], TODAY, set())
        self.assertTrue(first and "missed" in first[0])
        again, _ = watch.lines(con, [it], TODAY, reported)
        self.assertEqual(again, [])

    def test_expiry_can_be_set_per_item(self):
        it = self.item(TODAY - timedelta(days=10), amount="99.00", expires=str(TODAY + timedelta(days=1)))
        self.assertEqual(self.status(it, TODAY), "not yet seen")

    def test_item_without_amount_is_a_reminder(self):
        self.assertEqual(self.status(self.item(TODAY, amount=""), TODAY), "reminder")


if __name__ == "__main__":
    unittest.main()
