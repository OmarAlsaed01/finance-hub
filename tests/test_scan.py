import unittest

import scan

# Test inputs are assembled at runtime so this file never matches the scan itself.
MX = "MX" + "-MBR-" + "0000aaaa"
ACT = "AC" + "T-0123abcd-4567-89ef"
MAIL = "someone@" + "gmail.com"
PATH = "C:" + "\\Users\\someone\\x"


class ScanTest(unittest.TestCase):
    def test_fixed_rules_catch_each_pattern(self):
        text = "\n".join(["clean line", MX, ACT, MAIL, PATH])
        hits = dict((name, no) for no, name in scan.find(text, scan.FIXED))
        self.assertEqual(hits, {"MX member id": 2, "MX account id": 3, "Gmail address": 4,
                                "Windows user path": 5})

    def test_clean_text_has_no_hits(self):
        self.assertEqual(scan.find("conn-example-1/acct-example-1 = 'checking'", scan.FIXED), [])

    def test_last4_rule_needs_exact_four_digits(self):
        rules = {"last4": r"(?<!\d)4321(?!\d)"}
        self.assertEqual(scan.find("card (4321)\nid 1432100", rules), [(1, "last4")])

    def test_short_names_drop_the_last4_and_keep_multiword_names(self):
        names = ["FAKE CHECKING (1234)", "Fake Card ...5678", "Crypto (9012)", "Fake Bank"]
        self.assertEqual(scan.short_names(names), ["FAKE CHECKING", "Fake Bank", "Fake Card"])

    def test_short_name_rule_is_case_sensitive(self):
        rules = {"short": r"(?-i:\bFAKE CHECKING\b)"}
        self.assertEqual(scan.find("e.g. FAKE CHECKING\nfake checking in prose", rules), [(1, "short")])

    def test_scanner_source_does_not_match_its_own_fixed_rules(self):
        with open(scan.__file__, encoding="utf-8") as f:
            self.assertEqual(scan.find(f.read(), scan.FIXED), [])


if __name__ == "__main__":
    unittest.main()
