import unittest

import registry


class RegistryTest(unittest.TestCase):
    def test_unlisted_account_is_active(self):
        s = registry.account_settings({})
        self.assertEqual((registry.status(s, "c/a"), registry.kind(s, "c/a")), ("active", ""))
        self.assertTrue(registry.in_totals(s, "c/a"))

    def test_statuses_from_accounts_table(self):
        s = registry.account_settings({"accounts": {"c/h": {"kind": "hsa", "status": "dormant"},
                                                    "c/x": {"status": "excluded"}}})
        self.assertEqual(registry.status(s, "c/h"), "dormant")
        self.assertFalse(registry.in_totals(s, "c/h"))
        self.assertEqual(registry.status(s, "c/x"), "excluded")

    def test_older_kinds_table_still_works_and_ignore_means_excluded(self):
        s = registry.account_settings({"kinds": {"c/a": "checking", "c/z": "ignore"}})
        self.assertEqual((registry.kind(s, "c/a"), registry.status(s, "c/a")), ("checking", "active"))
        self.assertEqual(registry.status(s, "c/z"), "excluded")

    def test_dormant_flag_and_label(self):
        s = registry.account_settings({"accounts": {"c/r": {"status": "dormant", "dormant_flag": "zero_or_shares",
                                                            "label": "unvested"}}})
        self.assertEqual((registry.dormant_flag(s, "c/r"), registry.label(s, "c/r")), ("zero_or_shares", "unvested"))
        self.assertEqual(registry.dormant_flag(s, "c/other"), "nonzero")
        with self.assertRaises(ValueError):
            registry.account_settings({"accounts": {"c/r": {"dormant_flag": "sometimes"}}})

    def test_vested_pct(self):
        s = registry.account_settings({"accounts": {"c/k": {"vested_pct": "0.85"}}})
        self.assertEqual(str(registry.vested_pct(s, "c/k")), "0.85")
        self.assertIsNone(registry.vested_pct(s, "c/other"))
        for bad in ("1.5", "-0.1", "most"):
            with self.assertRaises(ValueError):
                registry.account_settings({"accounts": {"c/k": {"vested_pct": bad}}})

    def test_unknown_status_is_an_error(self):
        with self.assertRaises(ValueError):
            registry.account_settings({"accounts": {"c/a": {"status": "sleepy"}}})


if __name__ == "__main__":
    unittest.main()
