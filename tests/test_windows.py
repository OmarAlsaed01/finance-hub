import unittest

import windows as w
from tests.fixtures import DAY

NOW = 1_800_000_000


class DailyWindows(unittest.TestCase):
    def test_always_one_full_45_day_window_first(self):
        self.assertEqual(w.daily_windows(NOW, {}, None), [(NOW - w.WINDOW, NOW)])
        self.assertEqual(w.daily_windows(NOW, {"x": NOW - DAY}, None), [(NOW - w.WINDOW, NOW)])

    def test_never_good_account_adds_nothing_its_followup_covers_it(self):
        self.assertEqual(len(w.daily_windows(NOW, {"x": None}, None)), 1)

    def test_old_last_good_adds_one_older_window(self):
        wins = w.daily_windows(NOW, {"x": NOW - DAY, "y": NOW - 44 * DAY}, None)
        self.assertEqual(wins, [(NOW - w.WINDOW, NOW), (NOW - 2 * w.WINDOW, NOW - w.WINDOW)])

    def test_old_pending_also_triggers_recovery(self):
        self.assertEqual(len(w.daily_windows(NOW, {"x": NOW - DAY}, NOW - 50 * DAY)), 2)

    def test_lookback_capped_at_two_windows(self):
        self.assertEqual(len(w.daily_windows(NOW, {"x": NOW - 400 * DAY}, None)), 2)

    def test_windows_are_inside_45_days(self):
        self.assertLess(w.WINDOW, 45 * DAY)


class OtherWindows(unittest.TestCase):
    def test_backfill_is_two_contiguous_windows(self):
        (s1, e1), (s2, e2) = w.backfill_windows(NOW)
        self.assertEqual((e1, e2), (NOW, s1))

    def test_followup_is_the_older_window(self):
        self.assertEqual(w.followup_window(NOW), (NOW - 2 * w.WINDOW, NOW - w.WINDOW))


class NoDatabase(unittest.TestCase):
    def test_missing_db_gives_empty_state(self):
        s = w.load_state("does-not-exist.sqlite")
        self.assertEqual((s.last_good, s.oldest_pending, s.last_ok, s.needs_backfill), ({}, None, None, []))


if __name__ == "__main__":
    unittest.main()
