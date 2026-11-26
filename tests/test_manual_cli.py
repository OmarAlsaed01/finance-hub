"""manual.py as Claude will drive it: no prompts, --json, --dry-run, source. Invented data."""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest import mock

import config
import manual
import manual_store
from tests.test_manual_model import ANCHOR, HSA

EXAMPLE = config.ROOT / "manual.example.toml"
OLD_HEADER = "date,account,type,amount,not_included,note\n"


def example_log():
    # The rows documented at the bottom of manual.example.toml
    return [{"date": "2026-11-20", "account": "hsa", "type": "trueup", "amount": "500.02"},
            {"date": "2026-11-21", "account": "savings", "type": "trueup", "amount": "10000.00"},
            {"date": "2026-11-21", "account": "card", "type": "snapshot", "amount": "-30.00"}]


class TrueupFlags(unittest.TestCase):
    def test_deposit_in_window_without_a_flag_is_an_error_not_a_prompt(self):
        with self.assertRaises(manual.UsageError) as cm:
            manual.trueup(HSA, ANCHOR, date(2026, 12, 1), Decimal("500.02"))
        self.assertIn("2026-11-27", str(cm.exception))
        self.assertIn("--none-posted", str(cm.exception))

    def test_posted_flag_marks_the_rest_as_not_posted(self):
        row, res = manual.trueup(HSA, ANCHOR, date(2026, 12, 1), Decimal("600.02"), posted=[date(2026, 11, 27)])
        self.assertEqual((row["not_included"], res["drift"]), ("", "0.00"))

    def test_none_posted_keeps_the_deposit_in_the_projection(self):
        row, res = manual.trueup(HSA, ANCHOR, date(2026, 12, 1), Decimal("500.02"), none_posted=True)
        self.assertEqual((row["not_included"], res["not_posted"], res["drift"]), ("2026-11-27", ["2026-11-27"], "0.00"))

    def test_all_posted_and_drift(self):
        _, res = manual.trueup(HSA, ANCHOR, date(2026, 12, 1), Decimal("600.10"), all_posted=True)
        self.assertEqual((res["projected"], res["drift"]), ("600.02", "0.08"))

    def test_posted_date_outside_the_window_is_rejected(self):
        with self.assertRaises(manual.UsageError):
            manual.trueup(HSA, ANCHOR, date(2026, 12, 1), Decimal("1"), posted=[date(2026, 11, 1)])

    def test_no_deposits_in_window_needs_no_flag(self):
        _, res = manual.trueup(HSA, ANCHOR, date(2026, 11, 25), Decimal("500.02"))
        self.assertEqual(res["drift"], "0.00")


class CommandLine(unittest.TestCase):
    """main() end to end, with the files pointed at a temp folder."""

    def setUp(self):
        self._d = tempfile.TemporaryDirectory()
        self.addCleanup(self._d.cleanup)
        d = Path(self._d.name)
        self.log = d / "log.csv"
        self.log.write_text(OLD_HEADER + "2026-11-20,hsa,trueup,500.02,,\n")
        defs = d / "manual.toml"
        defs.write_text(EXAMPLE.read_text(encoding="utf-8"), encoding="utf-8")
        for name, value in (("LOG_PATH", self.log), ("DEFS_PATH", defs)):
            p = mock.patch.object(manual_store, name, value)
            p.start()
            self.addCleanup(p.stop)

    def run_cli(self, *argv):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = manual.main(list(argv))
        return code, buf.getvalue()

    def test_dry_run_writes_nothing(self):
        before = self.log.read_text()
        code, out = self.run_cli("trueup", "hsa", "2026-12-01", "600.02", "--all-posted", "--dry-run", "--json")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["saved"], False)
        self.assertEqual(self.log.read_text(), before)

    def test_missing_flag_exits_2_with_json_error(self):
        code, out = self.run_cli("trueup", "hsa", "2026-12-01", "600.02", "--json")
        self.assertEqual(code, 2)
        self.assertIn("2026-11-27", json.loads(out)["error"])

    def test_write_records_source_and_upgrades_an_old_header(self):
        code, _ = self.run_cli("event", "hsa", "2026-12-02", "5.00", "--note", "top-up", "--source", "claude-chat")
        self.assertEqual(code, 0)
        rows = manual.read_log()
        self.assertEqual(self.log.read_text().splitlines()[0], ",".join(manual.FIELDS))
        self.assertEqual([(r["type"], r["source"]) for r in rows], [("trueup", ""), ("event", "claude-chat")])
        self.assertEqual(rows[0]["amount"], "500.02")  # the old row survived the header upgrade

    def test_show_and_check_json(self):
        code, out = self.run_cli("show", "--date", "2026-12-31", "--json")
        hsa = next(a for a in json.loads(out) if a["id"] == "hsa")
        self.assertEqual((hsa["balance"], hsa["source"]), ("1000.02", "estimated"))
        code, out = self.run_cli("check", "--json")
        self.assertTrue(any(r["account"] == "hsa" and r["ok"] for r in json.loads(out)))

    def test_bad_amount_and_unknown_account_are_clear_errors(self):
        self.assertEqual(self.run_cli("event", "hsa", "2026-12-02", "abc")[0], 2)
        code, out = self.run_cli("event", "nope", "2026-12-02", "1.00")
        self.assertEqual(code, 2)
        self.assertIn("accounts: hsa, savings, card", out)  # the error names the valid accounts


class Readable(unittest.TestCase):
    def test_example_file_parses_and_its_expect_lines_pass(self):
        defs = manual.load_defs(EXAMPLE)
        self.assertEqual(sorted(defs), ["card", "hsa", "savings"])
        results = manual.check(defs, example_log())
        self.assertTrue(results and all(r["ok"] for r in results), results)

    def test_describe_shows_unposted_interest(self):
        # Regression: a renamed key broke this line and every health report after 2026-11-21.
        defs, log = manual.load_defs(EXAMPLE), example_log()
        line = manual.describe(defs["savings"], log, date(2026, 11, 25))
        self.assertIn("interest earned since the last posting", line)

    def test_describe_labels_estimates_and_stale_snapshots(self):
        defs, log = manual.load_defs(EXAMPLE), example_log()
        self.assertIn("estimated", manual.describe(defs["hsa"], log, date(2026, 12, 31)))
        self.assertIn("STALE", manual.describe(defs["card"], log, date(2027, 1, 30)))


if __name__ == "__main__":
    unittest.main()
