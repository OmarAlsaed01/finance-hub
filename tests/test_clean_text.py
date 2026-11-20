import unittest

from clean_text import clean


class CleanTextTest(unittest.TestCase):
    def test_collapses_whitespace_and_strips(self):
        self.assertEqual(clean("  FAKE \t CAFE\n\n 42  "), "FAKE CAFE 42")

    def test_drops_invisible_and_control_characters(self):
        # zero-width space, right-to-left override, NUL, bell
        self.assertEqual(clean("PA​Y‮ME\x00NT\x07"), "PAYMENT")

    def test_nfkc_folds_lookalikes(self):
        self.assertEqual(clean("ＦＡＫＥ"), "FAKE")  # full-width letters

    def test_cut_to_80(self):
        self.assertEqual(len(clean("x" * 500)), 80)

    def test_non_string_is_empty(self):
        self.assertEqual(clean(None), "")
        self.assertEqual(clean(12), "")

    def test_keeps_normal_unicode_letters(self):
        self.assertEqual(clean("Café Zürich"), "Café Zürich")


if __name__ == "__main__":
    unittest.main()
