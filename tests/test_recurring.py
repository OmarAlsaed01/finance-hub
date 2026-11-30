"""Recurring runway entries (recurring.py). Invented data only."""
import unittest
from datetime import date
from decimal import Decimal

import recurring


def entry(**kw):
    e = {"label": "x", "account": "CHECKING", "amount": [{"value": "-10.00", "from": date(2026, 1, 1)}]}
    e.update(kw)
    good, errors = recurring.validate([e])
    assert not errors, errors
    return good[0]


def dates(e, first, last, holidays=()):
    return [str(d) for d, _, _ in recurring.occurrences(e, first, last, holidays)]


class ScheduleTest(unittest.TestCase):
    def test_every_days_from_anchor(self):
        e = entry(every_days=7, anchor=date(2026, 11, 6))
        self.assertEqual(dates(e, date(2026, 11, 10), date(2026, 11, 30)), ["2026-11-13", "2026-11-20", "2026-11-27"])

    def test_day_of_month_clamps_and_last(self):
        self.assertEqual(dates(entry(day_of_month=31), date(2027, 1, 1), date(2027, 3, 31)),
                         ["2027-01-31", "2027-02-28", "2027-03-31"])
        self.assertEqual(dates(entry(day_of_month="last"), date(2027, 2, 1), date(2027, 2, 28)), ["2027-02-28"])

    def test_every_months_yearly_and_half_yearly(self):
        yearly = entry(every_months=12, anchor=date(2026, 3, 15))
        self.assertEqual(dates(yearly, date(2026, 1, 1), date(2028, 1, 1)), ["2026-03-15", "2027-03-15"])
        half = entry(every_months=6, anchor=date(2026, 2, 9))
        self.assertEqual(dates(half, date(2026, 2, 1), date(2027, 2, 28)), ["2026-02-09", "2026-08-09", "2027-02-09"])

    def test_start_stop_skip(self):
        e = entry(every_days=7, anchor=date(2026, 5, 5), start=date(2026, 5, 12), stop=date(2026, 5, 24),
                  skip=[date(2026, 5, 19)])
        self.assertEqual(dates(e, date(2026, 5, 1), date(2026, 6, 30)), ["2026-05-12"])

    def test_prior_business_day_shift(self):
        # Fridays; Dec 25 and Jan 1 are holidays -> Thursday before. A Saturday date -> Friday.
        e = entry(every_days=7, anchor=date(2026, 12, 18), shift="prior_business_day")
        self.assertEqual(dates(e, date(2026, 12, 18), date(2027, 1, 8), {date(2026, 12, 25), date(2027, 1, 1)}),
                         ["2026-12-18", "2026-12-24", "2026-12-31", "2027-01-08"])
        sat = entry(day_of_month=5, shift="prior_business_day")
        self.assertEqual(dates(sat, date(2026, 12, 1), date(2026, 12, 31)), ["2026-12-04"])

    def test_shift_pulls_a_date_from_just_after_the_window(self):
        e = entry(day_of_month=1, shift="prior_business_day")
        self.assertEqual(dates(e, date(2026, 12, 20), date(2026, 12, 31), {date(2027, 1, 1)}), ["2026-12-31"])

    def test_shifted_occurrence_uses_the_amount_of_its_scheduled_date(self):
        e = entry(day_of_month=1, shift="prior_business_day",
                  amount=[{"value": "100.00", "from": date(2026, 1, 1)}, {"value": "120.00", "from": date(2027, 1, 1)}])
        [(lands, scheduled, amount)] = recurring.occurrences(e, date(2026, 12, 30), date(2026, 12, 31), {date(2027, 1, 1)})
        self.assertEqual((str(lands), str(scheduled), amount), ("2026-12-31", "2027-01-01", Decimal("120.00")))

    def test_no_flow_before_the_first_amount(self):
        e = entry(day_of_month=10, amount=[{"value": "-5.00", "from": date(2026, 12, 15)}])
        self.assertEqual(dates(e, date(2026, 12, 1), date(2027, 1, 31)), ["2027-01-10"])


class ValidateTest(unittest.TestCase):
    def test_bad_entries_are_reported_not_raised(self):
        base = {"label": "b", "account": "A", "amount": [{"value": "1.00", "from": date(2026, 1, 1)}]}
        bad = [dict(base), dict(base, every_days=7), dict(base, every_days=7, anchor=date(2026, 1, 1), day_of_month=3),
               dict(base, day_of_month=40), {"label": "n", "account": "A", "day_of_month": 1},
               dict(base, day_of_month=1, amount=[{"value": "1", "from": date(2026, 1, 1)}] * 2),
               dict(base, day_of_month=1, shift="next"), dict(base, day_of_month=1, burn_share="2"),
               dict(base, day_of_month=1, account="")]
        good, errors = recurring.validate(bad + [dict(base, day_of_month=1)])
        self.assertEqual((len(good), len(errors)), (1, len(bad)))


class BurnTest(unittest.TestCase):
    def test_monthly_figures(self):
        d = date(2026, 12, 1)
        self.assertEqual(recurring.burn(entry(day_of_month=3), d), Decimal("10.00"))
        self.assertEqual(recurring.burn(entry(every_months=12, anchor=d), d), Decimal("10.00") / 12)
        weekly = recurring.burn(entry(every_days=7, anchor=d), d)
        self.assertAlmostEqual(float(weekly), 10 * 365.25 / 12 / 7, places=6)

    def test_share_money_in_and_opt_out(self):
        d = date(2026, 12, 1)
        self.assertEqual(recurring.burn(entry(day_of_month=3, burn_share="0.5"), d), Decimal("5.00"))
        pay = [{"value": "50.00", "from": date(2026, 1, 1)}]
        self.assertEqual(recurring.burn(entry(day_of_month=3, amount=pay), d), 0)               # income: not burn
        self.assertEqual(recurring.burn(entry(day_of_month=3, amount=pay, burn=True), d), Decimal("-50.00"))
        self.assertEqual(recurring.burn(entry(day_of_month=3, burn=False), d), 0)              # savings move
        self.assertEqual(recurring.burn(entry(day_of_month=3, stop=date(2026, 11, 1)), d), 0)  # stopped


if __name__ == "__main__":
    unittest.main()
