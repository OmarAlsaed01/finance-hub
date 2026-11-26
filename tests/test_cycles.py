"""Card cycles and statement balances (cycles.py, hub.py summary). Invented data only."""
import sqlite3
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

import cycles
import hub
import raw_store
import rebuild
import windows
from tests.fixtures import acct, response, txn

T = int(datetime(2026, 11, 25, 12, 0).timestamp())


def ts(y, m, d):
    return int(datetime(y, m, d, 12, 0).timestamp())


class DatesTest(unittest.TestCase):
    def test_close_and_due_dates(self):
        c = cycles.validate({"k": {"close_day": 12, "due_day": 5}})["k"]
        d = cycles.describe(c, date(2026, 11, 25))
        self.assertEqual((d["last_close"], d["statement_due"], d["next_close"], d["next_due"]),
                         ("2026-11-12", "2026-12-05", "2026-12-12", "2027-01-05"))

    def test_due_in_the_same_month_as_the_close(self):
        c = cycles.validate({"k": {"close_day": 3, "due_day": 28}})["k"]
        self.assertEqual(cycles.describe(c, date(2026, 11, 25))["statement_due"], "2026-11-28")

    def test_last_day_of_month_and_short_months(self):
        c = cycles.validate({"k": {"close_day": "last", "due_day": "last"}})["k"]
        d = cycles.describe(c, date(2026, 11, 25))
        self.assertEqual((d["last_close"], d["statement_due"], d["next_close"]),
                         ("2026-10-31", "2026-11-30", "2026-11-30"))
        self.assertEqual(cycles.last_close(31, date(2027, 2, 28)), date(2027, 2, 28))
        self.assertEqual(cycles.last_close(31, date(2027, 1, 5)), date(2026, 12, 31))

    def test_saturday_due_paid_friday(self):
        sat = date(2026, 11, 28)
        friday = cycles.validate({"k": {"close_day": 1, "due_day": 2, "saturday_paid_friday": True}})["k"]
        same = cycles.validate({"k": {"close_day": 1, "due_day": 2, "saturday_paid_friday": False}})["k"]
        self.assertEqual(cycles.pay_date(sat, friday), (date(2026, 11, 27), None))
        self.assertEqual(cycles.pay_date(sat, same), (sat, None))
        self.assertEqual(cycles.pay_date(date(2026, 12, 1), friday), (date(2026, 12, 1), None))

    def test_weekend_rules_per_day(self):
        sat, sun = date(2026, 11, 28), date(2026, 11, 29)
        self.assertEqual(cycles.pay_date(sat, {"saturday_pay": "monday"})[0], date(2026, 11, 30))
        self.assertEqual(cycles.pay_date(sun, {"sunday_pay": "friday"})[0], date(2026, 11, 27))
        self.assertEqual(cycles.pay_date(sun, {"sunday_pay": "monday"})[0], date(2026, 11, 30))
        self.assertEqual(cycles.pay_date(sun, {"sunday_pay": "same"}), (sun, None))

    def test_weekend_due_without_a_rule_is_flagged_not_guessed(self):
        sun = date(2026, 11, 29)
        day, note = cycles.pay_date(sun, {"saturday_pay": "friday"})
        self.assertEqual(day, sun)
        self.assertIn("sunday_pay", note)
        c = cycles.validate({"k": {"close_day": 12, "due_day": 5}})["k"]  # 2026-12-05 is a Saturday
        d = cycles.describe(c, date(2026, 11, 25))
        self.assertEqual(d["statement_pay_date"], "2026-12-05")
        self.assertIn("saturday_pay", d["statement_pay_note"])
        self.assertIsNone(d["next_pay_note"])  # 2027-01-05 is a Tuesday

    def test_close_day_itself_counts_as_closed(self):
        self.assertEqual(cycles.last_close(12, date(2026, 11, 12)), date(2026, 11, 12))
        self.assertEqual(cycles.next_close(12, date(2026, 11, 12)), date(2026, 12, 12))

    def test_bad_settings_are_refused(self):
        for bad in ({"close_day": 0, "due_day": 5}, {"close_day": 12, "due_day": "end"}, {"due_day": 5},
                    {"close_day": 12, "due_day": 5, "sunday_pay": "tuesday"}):
            with self.assertRaises(ValueError):
                cycles.validate({"k": bad})


class StatementTest(unittest.TestCase):
    def setUp(self):
        self._d = tempfile.TemporaryDirectory()
        self.addCleanup(self._d.cleanup)
        raw, db = Path(self._d.name) / "raw", Path(self._d.name) / "hub.sqlite"
        card = acct("c", conn="b1", name="Fake Card", balance="-130.00", txns=[
            txn("1", "-40.00", ts(2026, 10, 20)),           # before the close: in the statement
            txn("2", "-25.00", ts(2026, 11, 12)),           # on the close day: in the statement
            txn("3", "-70.00", ts(2026, 11, 14)),           # after: new charge
            txn("4", "30.00", ts(2026, 11, 20)),            # after: a payment
            txn("5", "-9.99", 0, pending=True),             # pending: never counted
        ])
        short = acct("s", conn="b1", name="Fake New Card", balance="-5.00", txns=[txn("9", "-5.00", ts(2026, 11, 20))])
        raw_store.save(raw, T, T - windows.WINDOW, T, "main", None, 200, response([card, short]))
        rebuild.rebuild(raw, db)
        self.con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        self.addCleanup(self.con.close)
        self.cfg = {"cycles": {"b1/c": {"close_day": 12, "due_day": 5, "close_confirmed": True},
                               "b1/s": {"close_day": 12, "due_day": 5},
                               "manual_card": {"close_day": "last", "due_day": "last"}}}

    def summary(self):
        defs = {"manual_card": {"id": "manual_card", "name": "Fake Manual Card", "type": "snapshot", "kind": "card"}}
        log = [{"date": "2026-11-21", "account": "manual_card", "type": "snapshot", "amount": "-12.00",
                "not_included": "", "note": "", "source": "manual"}]
        return {a["id"]: a for a in hub.summary(self.con, self.cfg, defs, log, [], date(2026, 11, 25))["accounts"]}

    def test_statement_from_history(self):
        c = self.summary()["b1/c"]["cycle"]
        # balance -130 minus (-70 + 30) posted after Nov 12 = -90 at the close
        self.assertEqual((c["statement_balance"], c["since_close"], c["payments_since_close"], c["statement_remaining"]),
                         ("-90.00", "-40.00", "30.00", "-60.00"))
        self.assertEqual(c["charges_since_close"], "-70.00")  # debits only: the -70 charge, not the payment
        self.assertTrue(c["close_confirmed"])
        self.assertEqual(c["statement_due"], "2026-12-05")

    def test_short_history_gives_no_statement(self):
        c = self.summary()["b1/s"]["cycle"]
        self.assertIsNone(c["statement_balance"])
        self.assertEqual(c["statement_source"], "history too short")
        self.assertFalse(c["close_confirmed"])

    def test_unlinked_card_gets_dates_only(self):
        a = self.summary()["manual_card"]
        self.assertEqual((a["balance"], a["cycle"]["statement_due"], a["cycle"]["statement_balance"]),
                         ("-12.00", "2026-11-30", None))

    def test_accounts_without_a_cycle_have_null(self):
        self.cfg["cycles"] = {}
        self.assertIsNone(self.summary()["b1/c"]["cycle"])

    def test_text_view_flags_an_unconfirmed_close(self):
        s = hub.summary(self.con, self.cfg, {}, [], [], date(2026, 11, 25))
        self.assertIn("[close day unconfirmed]", hub.as_text(s))

    def test_text_view_of_an_unlinked_card_has_no_null_statement(self):
        defs = {"manual_card": {"id": "manual_card", "name": "Fake Manual Card", "type": "snapshot", "kind": "card"}}
        text = hub.as_text(hub.summary(self.con, self.cfg, defs, [], [], date(2026, 11, 25)))
        self.assertNotIn("statement None", text)
        self.assertIn("closed 2026-10-31, due 2026-11-30", text)

    def test_a_bad_entry_marks_only_that_card(self):
        self.cfg["cycles"]["b1/s"] = {"close_day": 40, "due_day": 5}
        s = self.summary()
        self.assertIn("close_day", s["b1/s"]["cycle"]["error"])
        self.assertEqual(s["b1/c"]["cycle"]["statement_balance"], "-90.00")
        self.assertIn("cycle: config.toml", hub.as_text(hub.summary(self.con, self.cfg, {}, [], [], date(2026, 11, 25))))


if __name__ == "__main__":
    unittest.main()
