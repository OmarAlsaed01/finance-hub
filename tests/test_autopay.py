"""Autopay watch items built from card cycles (autopay.py). Invented data only."""
import sqlite3
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

import autopay
import hub
import raw_store
import rebuild
import windows
from tests.fixtures import acct, response, txn

T = int(datetime(2026, 11, 25, 12, 0).timestamp())


def ts(y, m, d):
    return int(datetime(y, m, d, 12, 0).timestamp())


class AutopayTest(unittest.TestCase):
    def setUp(self):
        self._d = tempfile.TemporaryDirectory()
        self.addCleanup(self._d.cleanup)
        raw, db = Path(self._d.name) / "raw", Path(self._d.name) / "hub.sqlite"
        card = acct("c", conn="b1", name="Fake Card", balance="-130.00", txns=[
            txn("1", "-40.00", ts(2026, 10, 20)),
            txn("2", "-25.00", ts(2026, 11, 10)),   # statement closes Nov 10 at -90.00
            txn("3", "-70.00", ts(2026, 11, 14)),
            txn("4", "30.00", ts(2026, 11, 20)),    # early payment: autopay should pull 60.00
        ])
        paid = acct("p", conn="b1", name="Fake Paid Card", balance="0.00", txns=[
            txn("5", "-20.00", ts(2026, 11, 1)),
            txn("6", "20.00", ts(2026, 11, 18)),    # statement paid in full early
        ])
        short = acct("s", conn="b1", name="Fake New Card", balance="-5.00", txns=[txn("7", "-5.00", ts(2026, 11, 20))])
        checking = acct("k", conn="b1", name="Fake Checking", balance="500.00", txns=[
            txn("8", "-60.00", ts(2026, 12, 4)),    # the autopay, two days before the pay date
        ])
        raw_store.save(raw, T, T - windows.WINDOW, T, "main", None, 200, response([card, paid, short, checking]))
        rebuild.rebuild(raw, db)
        self.con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        self.addCleanup(self.con.close)
        every = {"close_day": 10, "due_day": 6, "pay_from": "Fake Checking"}
        self.cfg = {"cycles": {"b1/c": dict(every), "b1/p": dict(every), "b1/s": dict(every),
                               "manual_card": {"close_day": "last", "due_day": "last", "pay_from": "Fake Checking"}}}
        self.defs = {"manual_card": {"id": "manual_card", "name": "Fake Manual Card", "type": "snapshot", "kind": "card"}}

    def items(self, today=date(2026, 11, 25), manual_items=()):
        return autopay.watch_items(self.con, self.cfg, self.defs, [], list(manual_items), today)

    def watch(self, today, manual_items=()):
        return hub.summary(self.con, self.cfg, self.defs, [], list(manual_items), today)["watch"]

    def test_amount_is_statement_minus_early_payments(self):
        it = next(i for i in self.items() if "Fake Card," in i["note"])
        self.assertEqual((it["date"], it["account"], it["amount"], it["source"]),
                         ("2026-12-06", "Fake Checking", "60.00", "cycle"))

    def test_paid_in_full_early_gives_no_item(self):
        self.assertFalse([i for i in self.items() if "Fake Paid Card" in i["note"]])

    def test_no_statement_balance_gives_a_reminder(self):
        notes = {i["note"].split(",")[0]: i.get("amount") for i in self.items()}
        self.assertIsNone(notes["autopay for Fake Bank b1 / Fake New Card"])
        self.assertIsNone(notes["autopay for Fake Manual Card"])
        st = {w["note"].split(",")[0]: w["status"] for w in self.watch(date(2026, 11, 25))}
        self.assertEqual(st["autopay for Fake Manual Card"], "reminder")

    def test_card_without_pay_from_gets_no_item(self):
        del self.cfg["cycles"]["b1/c"]["pay_from"]
        self.assertFalse([i for i in self.items() if "Fake Card," in i["note"]])

    def test_the_checking_debit_matches(self):
        w = next(w for w in self.watch(date(2026, 12, 6)) if "Fake Card," in w["note"])
        self.assertEqual((w["status"], w["source"], w["amount"]), ("seen", "cycle", "60.00"))

    def test_hand_written_item_on_the_same_date_and_account_wins(self):
        hand = {"date": date(2026, 12, 6), "account": "fake checking", "amount": "61.00", "note": "typed in"}
        items = self.items(manual_items=[hand])
        self.assertIn("typed in", [i["note"] for i in items])
        self.assertFalse([i for i in items if i.get("source") == "cycle" and i["date"] == "2026-12-06"])

    def test_hand_written_item_a_day_apart_does_not_hide_another_card(self):
        hand = {"date": date(2026, 12, 4), "account": "Fake Checking", "amount": "61.00", "note": "other card"}
        self.assertTrue([i for i in self.items(manual_items=[hand]) if "Fake Card," in i["note"]])

    def test_a_new_statement_replaces_the_old_item(self):
        it = next(i for i in self.items(today=date(2026, 12, 13)) if "Fake Card," in i["note"])
        self.assertEqual(it["date"], "2027-01-06")
        self.assertIn("statement closed 2026-12-10", it["note"])


if __name__ == "__main__":
    unittest.main()
