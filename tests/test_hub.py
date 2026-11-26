"""hub.py summary: the read-only view Claude reads. Invented data."""
import json
from decimal import Decimal
import sqlite3
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

import hub
import raw_store
import rebuild
import windows
from tests.fixtures import acct, response
from tests.test_manual_model import ANCHOR, HSA

T = int(datetime(2026, 11, 25, 12, 0).timestamp())


class SummaryTest(unittest.TestCase):
    def setUp(self):
        self._d = tempfile.TemporaryDirectory()
        self.addCleanup(self._d.cleanup)
        raw, db = Path(self._d.name) / "raw", Path(self._d.name) / "hub.sqlite"
        raw_store.save(raw, T, T - windows.WINDOW, T, "main", None, 200,
                       response([acct("a", conn="c1", balance="12.50", avail="10.00"),
                                 acct("h", conn="c2", name="Fake HSA", balance="0.00"),
                                 acct("x", conn="c3", name="Fake Hidden")]))
        rebuild.rebuild(raw, db)
        self.con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        self.addCleanup(self.con.close)
        cfg = {"accounts": {"c2/h": {"kind": "hsa", "status": "dormant", "label": "unvested RSU (not in totals)"},
                            "c3/x": {"status": "excluded"}}}
        items = [{"date": "2026-11-25", "account": "Fake", "amount": "99.00", "note": "watch me"}]
        self.s = hub.summary(self.con, cfg, {"hsa": HSA}, ANCHOR, items, date(2026, 11, 25))

    def test_synced_estimated_and_flags(self):
        by_name = {a["name"]: a for a in self.s["accounts"]}
        a = by_name["Fake Bank c1 / Fake Checking"]
        self.assertEqual((a["source"], a["balance"], a["available"], a["in_totals"]), ("synced", "12.50", "10.00", True))
        self.assertFalse(by_name["Fake Bank c2 / Fake HSA"]["in_totals"])  # dormant
        self.assertEqual(by_name["Fake Bank c2 / Fake HSA"]["label"], "unvested RSU (not in totals)")
        self.assertIsNone(a["label"])
        self.assertNotIn("Fake Bank c3 / Fake Hidden", by_name)              # excluded
        est = next(x for x in self.s["accounts"] if x.get("id") == "hsa")
        self.assertEqual((est["source"], est["balance"]), ("estimated", "500.02"))

    def test_watch_and_last_pull(self):
        self.assertEqual(self.s["watch"][0]["status"], "pending")
        self.assertEqual(self.s["last_pull_status"], 200)

    def test_every_account_has_the_same_keys(self):
        self.assertEqual({tuple(a) for a in self.s["accounts"]}, {hub.KEYS})

    def test_totals(self):
        accounts = [{"balance": "100.00", "available": "70.00", "in_totals": True, "kind": "checking"},
                    {"balance": "-40.00", "in_totals": True, "kind": "card"},
                    {"balance": "500.00", "in_totals": True, "kind": "brokerage"},
                    {"balance": "7.00", "in_totals": True, "kind": ""},
                    {"balance": "900.00", "in_totals": False, "kind": "rsu_unvested"},
                    {"balance": None, "in_totals": False, "kind": "card"}]
        self.assertEqual(hub.totals(accounts), {"net_worth": "567.00", "cash": "100.00", "cards_owed": "-40.00",
                                                "invested": "500.00", "other": "7.00", "not_in_totals": "900.00",
                                                "pending_out": "30.00"})

    def test_vested_balance_only_where_vested_pct_is_set(self):
        self.assertEqual(hub._vested(1000000, Decimal("0.85")), "8500.00")
        self.assertIsNone(hub._vested(1000, None))
        by_name = {a["name"]: a for a in self.s["accounts"]}
        self.assertIsNone(by_name["Fake Bank c1 / Fake Checking"]["vested_balance"])

    def test_is_plain_json(self):
        json.dumps(self.s)  # no Decimals or dates left

    def test_works_without_a_database(self):
        s = hub.summary(None, {}, {"hsa": HSA}, ANCHOR, [], date(2026, 11, 25))
        self.assertEqual([a["source"] for a in s["accounts"]], ["estimated"])


if __name__ == "__main__":
    unittest.main()
