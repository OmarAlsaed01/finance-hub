"""Invented numbers with the same structure as the real accounts. Real checks: manual.py check."""
import unittest
from datetime import date
from decimal import Decimal

import manual_model as mm

D = Decimal
HSA = {"id": "hsa", "type": "projected", "flow": [
    {"amount": "100.00", "dates": ["2026-11-27", "2026-12-04", "2026-12-11", "2026-12-18", "2026-12-24"]},
    {"amount": "50.00", "every_days": 7, "start": "2027-01-08", "stop": "2027-01-29"}]}
SAVINGS = {"id": "sav", "type": "projected", "apy": [{"rate": "0.035", "from": "2026-01-01"}]}
CARD = {"id": "card", "type": "snapshot"}


def row(acct, d, kind, amount, not_included="", note=""):
    return {"account": acct, "date": d, "type": kind, "amount": amount, "not_included": not_included, "note": note}


ANCHOR = [row("hsa", "2026-11-20", "trueup", "500.02")]


class Flows(unittest.TestCase):
    def test_year_end_balance_with_thursday_holiday_shift(self):
        self.assertEqual(mm.project(HSA, ANCHOR, date(2026, 12, 31))["balance"], D("1000.02"))

    def test_weekly_flow_respects_stop_date(self):
        # 4 Fridays from 01-08 to the 01-29 stop, nothing after
        self.assertEqual(mm.project(HSA, ANCHOR, date(2027, 2, 28))["balance"], D("1200.02"))

    def test_nothing_on_or_before_the_anchor_date_is_added(self):
        self.assertEqual(mm.project(HSA, ANCHOR, date(2026, 11, 20))["balance"], D("500.02"))

    def test_one_off_event_after_anchor_counts(self):
        log = ANCHOR + [row("hsa", "2026-12-26", "event", "25.00", note="top-up")]
        self.assertEqual(mm.project(HSA, log, date(2026, 12, 31))["balance"], D("1025.02"))

    def test_money_refuses_floats(self):
        with self.assertRaises(TypeError):
            mm.money(1.1)


class InFlight(unittest.TestCase):
    def test_candidates_are_only_within_the_cutoff(self):
        self.assertEqual(mm.in_flight_candidates(HSA, date(2026, 12, 1)), [(date(2026, 11, 27), D("100.00"))])
        self.assertEqual(mm.in_flight_candidates(dict(HSA, in_flight_days=3), date(2026, 12, 1)), [])

    def test_deposit_not_yet_posted_stays_in_the_projection(self):
        log = ANCHOR + [row("hsa", "2026-12-01", "trueup", "500.02", not_included="2026-11-27")]
        self.assertEqual(mm.project(HSA, log, date(2026, 12, 2))["balance"], D("600.02"))
        self.assertEqual(mm.project(HSA, log, date(2026, 12, 31))["balance"], D("1000.02"))

    def test_drift_excludes_in_flight_deposits(self):
        late = row("hsa", "2026-12-01", "trueup", "500.02", not_included="2026-11-27")
        self.assertEqual(mm.drift(HSA, ANCHOR + [late], late), (D("600.02"), D("0.00")))
        off = row("hsa", "2026-12-01", "trueup", "600.10")
        self.assertEqual(mm.drift(HSA, ANCHOR + [off], off), (D("600.02"), D("0.08")))

    def test_first_true_up_has_no_drift(self):
        self.assertIsNone(mm.drift(HSA, ANCHOR, ANCHOR[0]))


class Interest(unittest.TestCase):
    def test_30_day_month_matches_the_closed_formula(self):
        log = [row("sav", "2026-11-01", "trueup", "10000.00")]
        got = mm.project(SAVINGS, log, date(2026, 11, 30))["balance"] - D("10000.00")
        formula = (D("10000.00") * ((D("1.035") ** (D(30) / 365)) - 1)).quantize(D("0.01"))
        self.assertEqual(got, formula)
        self.assertEqual(got, D("28.32"))

    def test_31_day_month(self):
        log = [row("sav", "2026-12-01", "trueup", "10000.00")]
        self.assertEqual(mm.project(SAVINGS, log, date(2026, 12, 31))["balance"], D("10029.26"))

    def test_mid_month_anchor_still_gets_a_full_month(self):
        # Decided 2026-11-21: assume the anchor balance held since the 1st.
        log = [row("sav", "2026-11-21", "trueup", "10000.00")]
        self.assertEqual(mm.project(SAVINGS, log, date(2026, 11, 30))["balance"], D("10028.32"))

    def test_interest_shows_as_accrued_before_it_posts(self):
        p = mm.project(SAVINGS, [row("sav", "2026-11-01", "trueup", "10000.00")], date(2026, 11, 15))
        self.assertEqual(p["balance"], D("10000.00"))
        self.assertGreater(p["accrued"], 0)

    def test_apy_change_takes_effect_on_its_date(self):
        lower = dict(SAVINGS, apy=SAVINGS["apy"] + [{"rate": "0.030", "from": "2026-12-16"}])
        log = [row("sav", "2026-12-01", "trueup", "10000.00")]
        self.assertLess(mm.project(lower, log, date(2026, 12, 31))["balance"],
                        mm.project(SAVINGS, log, date(2026, 12, 31))["balance"])

    def test_numeric_posting_day(self):
        acct = dict(SAVINGS, interest_posting_day=15)
        p = mm.project(acct, [row("sav", "2026-11-16", "trueup", "10000.00")], date(2026, 12, 15))
        self.assertEqual(p["accrued"], 0)  # posted on 12-15
        self.assertGreater(p["balance"], D("10000.00"))


class Snapshot(unittest.TestCase):
    def test_stale_after_35_days(self):
        log = [row("card", "2026-11-21", "snapshot", "-45.67")]
        s = mm.snapshot(CARD, log, date(2026, 12, 26))
        self.assertEqual((s["balance"], s["stale"]), (D("-45.67"), False))
        self.assertTrue(mm.snapshot(CARD, log, date(2026, 12, 27))["stale"])

    def test_no_snapshot_yet(self):
        self.assertIsNone(mm.snapshot(CARD, [], date(2026, 12, 1)))


if __name__ == "__main__":
    unittest.main()
