"""Runway projection (runway.py, runway_cards.py, spend.py). Invented data only."""
import json
import sqlite3
import tempfile
import unittest
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import hub
import raw_store
import rebuild
import runway
import runway_cards
import windows
from tests.fixtures import acct, response, txn

TODAY = date(2026, 11, 25)
T = int(datetime(2026, 11, 25, 12, 0).timestamp())
D1 = date(2026, 1, 1)


def ts(m, d, y=2026):
    return int(datetime(y, m, d, 12, 0).timestamp())


def rec(label, account, value, **kw):
    return dict({"label": label, "account": account, "amount": [{"value": value, "from": D1}]}, **kw)


CFG = {
    "accounts": {"b1/k": {"kind": "checking"}, "b1/c": {"kind": "card"}},
    "cycles": {"b1/c": {"close_day": 12, "due_day": 5, "pay_from": "Fake Checking"}},
    "runway": {
        "holidays": [date(2026, 12, 25)],
        "exclude_patterns": ["FAKE SAVINGS XFER"],
        "floors": {"Fake Checking": "600.00"},
        "recurring": [
            rec("pay", "Fake Checking", "500.00", every_days=14, anchor=date(2026, 12, 11), shift="prior_business_day"),
            rec("gym", "Fake Checking", "-20.00", day_of_month=10, match="FAKE GYM"),
            rec("stream", "Fake Card", "-12.00", day_of_month=1),
            rec("broken", "Fake Checking", "-1.00"),
        ]}}
WATCH_ROWS = [
    {"id": "w-1", "action": "add", "date": "2026-12-01", "account": "Fake Checking", "amount": "-25.00", "note": "bill"},
    {"id": "w-2", "action": "add", "date": "2026-11-25", "account": "Fake Checking", "amount": "-50.00", "note": "held?"},
    {"id": "w-3", "action": "add", "date": "2026-12-10", "account": "Fake Checking", "amount": "-20.00", "note": "gym"},
]
TOML_ITEMS = [{"date": date(2026, 11, 30), "account": "Fake Checking", "amount": "15.00", "note": "no sign"}]


class RunwayTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._d = tempfile.TemporaryDirectory()
        raw, db = Path(cls._d.name) / "raw", Path(cls._d.name) / "hub.sqlite"
        checking = acct("k", conn="b1", name="Fake Checking", balance="1000.00", avail="950.00", txns=[
            txn("1", "5.00", ts(10, 27)),                          # oldest row: 30 days covered
            txn("2", "-100.00", ts(11, 1), "FAKE GROCER"),         # variable spend
            txn("3", "-30.00", ts(11, 3), "FAKE CARD PAYMENT"),    # pairs with the card's +30.00
            txn("4", "-200.00", ts(11, 5), "FAKE SAVINGS XFER"),   # exclude pattern
            txn("5", "-20.00", ts(11, 10), "FAKE GYM"),            # recurring match
            txn("10", "40.00", ts(11, 15), "FAKE FRIEND"),         # matches a card purchase: not a transfer
        ])
        card = acct("c", conn="b1", name="Fake Card", balance="-70.00", txns=[
            txn("6", "-60.00", ts(10, 28), "FAKE SHOP"),
            txn("7", "30.00", ts(11, 4), "FAKE PAYMENT THANK YOU"),
            txn("8", "-40.00", ts(11, 14), "FAKE SHOP"),           # after the Nov 12 close
            txn("9", "-10.00", ts(11, 24), "FAKE SHOP", pending=True),
        ])
        for a in (checking, card):
            a["balance-date"] = T
        raw_store.save(raw, T, T - windows.WINDOW, T, "main", None, 200, response([checking, card]))
        rebuild.rebuild(raw, db)
        cls.con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        s = hub.summary(cls.con, CFG, {}, [], TOML_ITEMS, TODAY, WATCH_ROWS)
        cls.r = runway.project(s, CFG, cls.con, TODAY, 45)

    @classmethod
    def tearDownClass(cls):
        cls.con.close()
        cls._d.cleanup()

    def items(self, day):
        return [(i["kind"], i["label"], i["amount"]) for d in self.r["days"] if d["date"] == day for i in d["items"]]

    def test_start_is_balance_minus_holds(self):
        self.assertEqual(self.r["start"], {"balance": "1000.00", "pending_out": "50.00", "start_balance": "950.00",
                                           "as_of": "2026-11-25", "first_day": "2026-11-25"})

    def test_spend_average_and_exclusions(self):
        v = self.r["variable_spend"]
        self.assertEqual(v["days_covered"], 30)
        self.assertEqual({x["account"]: x["average"] for x in v["daily"]},
                         {"Fake Bank b1 / Fake Checking": "3.33", "Fake Bank b1 / Fake Card": "3.33"})
        self.assertEqual({x["rule"]: (x["count"], x["total"]) for x in v["excluded"]},
                         {"own transfer": (1, "-30.00"), "exclude pattern 1": (1, "-200.00"),
                          "recurring: gym": (1, "-20.00")})

    def test_no_description_or_pattern_comes_back(self):
        text = json.dumps(self.r)
        for word in ("GROCER", "CARD PAYMENT", "SAVINGS XFER", "FAKE GYM", "FAKE SHOP", "FRIEND", "THANK YOU"):
            self.assertNotIn(word, text.upper())

    def test_marked_one_off_leaves_the_average(self):
        import spend
        sp = spend.averages(self.con, {"b1/k": "checking", "b1/c": "card"}, TODAY,
                            one_offs=[(date(2026, 11, 2), -10000, None), (date(2026, 11, 14), -4000, "b1/k")])
        self.assertIn({"rule": "one-off", "count": 1, "total": "-100.00"}, sp["excluded"])
        self.assertEqual(sp["daily"]["b1/c"], Decimal(10000) / 30)  # the card's -40.00 isn't on b1/k: kept
        errors = []
        found = spend.one_offs([{"date": "2026-11-02", "amount": "-100.00"}, {"date": "2026-11-02"},
                                {"date": "2026-11-02", "amount": "-1.00", "account": "nope"}],
                               lambda t: None, errors)
        self.assertEqual((found, len(errors)), ([(date(2026, 11, 2), -10000, None)], 2))

    def test_recurring_note_shows_on_the_estimate(self):
        cfg = {**CFG, "runway": {**CFG["runway"], "recurring": [
            rec("stream", "Fake Card", "-12.00", day_of_month=1, note="date not known yet")]}}
        r = runway.project(hub.summary(self.con, cfg, {}, [], [], TODAY), cfg, self.con, TODAY, 45)
        notes = [i["note"] for d in r["days"] for i in d["items"] if i["kind"] == "autopay estimate"]
        self.assertTrue(notes and all(n.endswith("; date not known yet") for n in notes))

    def test_current_statement_from_the_watch_list(self):
        self.assertIn(("autopay", "autopay for Fake Bank b1 / Fake Card, statement closed 2026-11-12", "-30.00"),
                      self.items("2026-12-05"))

    def test_next_statement_estimate(self):
        # 40.00 charged since the close + 10.00 pending + 18 days x 3.33 + 12.00 recurring on Dec 1
        [(kind, _, amount)] = self.items("2027-01-05")
        self.assertEqual((kind, amount), ("autopay estimate", "-122.00"))

    def test_holiday_shift_and_watch_replaces_recurring(self):
        self.assertEqual([x[1] for x in self.items("2026-12-24")], ["pay"])
        self.assertEqual(self.items("2026-12-25"), [])
        self.assertEqual(self.items("2026-12-10"), [("watch", "gym", "-20.00")])

    def test_flags(self):
        self.assertEqual([x["id"] for x in self.r["skipped"]], [TOML_ID])
        self.assertEqual([x["label"] for x in self.r["possible_double_count"]], ["held?"])
        self.assertEqual(len(self.r["recurring_errors"]), 1)
        self.assertEqual(self.items("2026-12-01"), [("watch", "bill", "-25.00")])

    def test_balances_low_and_floor(self):
        total = Decimal("950.00")
        for d in self.r["days"]:
            total += Decimal(d["in"]) + Decimal(d["out"])
            self.assertEqual(d["balance"], str(total))
            self.assertEqual(d["below_floor"], total < 600)
        low = min(self.r["days"], key=lambda d: Decimal(d["balance"]))
        self.assertEqual(self.r["low"], {"date": low["date"], "balance": low["balance"]})
        self.assertEqual(len(self.r["below_floor"]), sum(d["below_floor"] for d in self.r["days"]))

    def test_free_cash_and_burn(self):
        self.assertEqual(self.r["free_cash"]["total"], "400.00")
        self.assertEqual(self.r["liquid_cash"], "1000.00")
        burn = Decimal(self.r["burn"]["monthly"])
        self.assertEqual(self.r["burn"]["recurring_monthly"], "32.00")  # gym + card stream; pay is not burn
        self.assertEqual(self.r["runway_months"], float((Decimal(400) / burn).quantize(Decimal("0.1"))))


TOML_ID = None


def setUpModule():
    global TOML_ID
    import watch_store
    TOML_ID = watch_store.toml_id(TOML_ITEMS[0])


class EdgeTest(unittest.TestCase):
    def test_days_bounds(self):
        s = {"accounts": [], "watch": []}
        with self.assertRaises(ValueError):
            runway.project(s, {}, None, TODAY, 0)
        r = runway.project(s, {}, None, TODAY, 3)
        self.assertEqual((len(r["days"]), r["variable_spend"], r["runway_months"]), (3, None, None))

    def test_autopay_without_an_amount_is_unknown(self):
        s = {"accounts": [{"id": "k", "name": "Fake Checking", "kind": "checking", "in_totals": True, "type": "synced",
                           "status": "active", "balance": "10.00", "available": None, "as_of": "2026-11-25"}],
             "watch": [{"id": "c-1", "date": "2026-12-01", "account": "Fake Checking", "source": "cycle",
                        "amount": None, "note": "autopay for a card", "status": "reminder"}]}
        s["watch"].append({"id": "w-9", "date": "2027-03-01", "account": "Fake Checking", "source": "watch_log",
                           "amount": "-5.00", "note": "later", "status": "pending"})
        r = runway.project(s, {}, None, TODAY, 10)  # the March item is past the window: left out
        self.assertEqual([u["date"] for u in r["unknown"]], ["2026-12-01"])
        self.assertEqual(r["days"][-1]["balance"], "10.00")

    def test_unlinked_card_counts_recurring_only(self):
        card = {"id": "m", "name": "Fake Manual Card", "type": "snapshot",
                "cycle": {"last_close": "2026-10-31", "next_close": "2026-11-30", "charges_since_close": None}}
        stream = __import__("recurring").validate([rec("s", "m", "-9.00", day_of_month=15)])[0]
        flows, unknown = runway_cards.statements(card, {"close_day": "last", "due_day": "last"}, Decimal(500), 0,
                                                 stream, TODAY, date(2027, 1, 31), set())
        # The statement closing Nov 30 has no recurring charge left; Dec 15 lands on the next one.
        self.assertEqual([(str(f["date"]), f["amount_cents"]) for f in flows], [("2027-01-31", Decimal("-900"))])
        self.assertEqual([u["date"] for u in unknown], ["2026-12-31", "2027-01-31"])


if __name__ == "__main__":
    unittest.main()
