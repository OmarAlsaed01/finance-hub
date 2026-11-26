"""Statement balances entered by hand for unlinked cards (manual_statement.py). Invented data only."""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest import mock

import autopay
import config
import hub
import manual
import manual_model as mm
import manual_statement as ms
import manual_store
import tools
import tools_write

CARD = {"id": "card", "name": "Example Card", "type": "snapshot", "kind": "card"}
CYCLES = {"card": {"close_day": "last", "due_day": 25, "pay_from": "Fake Checking", "close_confirmed": True}}


def row(day, kind, amount):
    return {"date": day, "account": "card", "type": kind, "amount": amount, "note": "", "source": "manual"}


class Check(unittest.TestCase):
    today = date(2026, 12, 3)

    def check(self, close, entered=None, amount="-80.00", acct=CARD, entry=CYCLES["card"]):
        return ms.statement_row(acct, entry, mm.day(close), mm.day(entered or close), mm.money(amount),
                                "", "manual", self.today)

    def test_row_is_a_statement_dated_on_the_close(self):
        r = self.check("2026-11-30", entered="2026-12-02")
        self.assertEqual((r["type"], r["date"], r["amount"]), ("statement", "2026-11-30", "-80.00"))

    def test_an_earlier_close_is_allowed(self):
        self.assertEqual(self.check("2026-10-31")["date"], "2026-10-31")

    def test_a_day_that_is_not_a_close_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "not a close date"):
            self.check("2026-11-29")

    def test_a_future_close_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "future"):
            self.check("2026-12-31")

    def test_entered_before_the_close_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "before"):
            self.check("2026-11-30", entered="2026-11-29")

    def test_a_positive_amount_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "negative"):
            self.check("2026-11-30", amount="80.00")

    def test_zero_is_allowed(self):
        self.assertEqual(self.check("2026-11-30", amount="0.00")["amount"], "0.00")

    def test_needs_a_cycle_and_a_snapshot_account(self):
        with self.assertRaisesRegex(ValueError, "cycles"):
            self.check("2026-11-30", entry=None)
        with self.assertRaisesRegex(ValueError, "snapshot"):
            self.check("2026-11-30", acct=dict(CARD, type="projected"))


class Reading(unittest.TestCase):
    today = date(2026, 12, 3)

    def summary(self, log):
        s = hub.summary(None, {"cycles": CYCLES}, {"card": CARD}, log, [], self.today)
        return next(a for a in s["accounts"] if a["id"] == "card")

    def test_statement_for_the_last_close_fills_the_cycle(self):
        c = self.summary([row("2026-11-30", "statement", "-80.00")])["cycle"]
        self.assertEqual((c["statement_balance"], c["payments_since_close"], c["statement_remaining"],
                          c["statement_source"]), ("-80.00", "0.00", "-80.00", "entered by hand"))
        self.assertIsNone(c["charges_since_close"])

    def test_payments_are_positive_events_after_the_close(self):
        log = [row("2026-11-30", "statement", "-80.00"), row("2026-11-30", "event", "5.00"),
               row("2026-12-01", "event", "30.00"), row("2026-12-02", "event", "-9.00")]
        c = self.summary(log)["cycle"]
        self.assertEqual((c["payments_since_close"], c["statement_remaining"]), ("30.00", "-50.00"))

    def test_paid_in_full_leaves_nothing_remaining(self):
        c = self.summary([row("2026-11-30", "statement", "-80.00"), row("2026-12-01", "event", "90.00")])["cycle"]
        self.assertEqual(c["statement_remaining"], "0.00")

    def test_an_older_statement_does_not_count(self):
        c = self.summary([row("2026-10-31", "statement", "-80.00")])["cycle"]
        self.assertIsNone(c["statement_balance"])
        self.assertEqual(c["statement_source"], "not synced: enter it by hand")

    def test_the_newest_row_for_the_close_wins(self):
        log = [row("2026-11-30", "statement", "-80.00"), row("2026-11-30", "statement", "-82.00")]
        self.assertEqual(self.summary(log)["cycle"]["statement_balance"], "-82.00")

    def test_a_statement_never_changes_the_balance(self):
        log = [row("2026-11-21", "snapshot", "-30.00"), row("2026-11-30", "statement", "-80.00")]
        self.assertEqual(self.summary(log)["balance"], "-30.00")


class Autopay(unittest.TestCase):
    today = date(2026, 12, 3)

    def items(self, log):
        accounts = hub.all_accounts(None, {"cycles": CYCLES}, {"card": CARD}, log, self.today)
        return autopay.generated(None, accounts, CYCLES)

    def test_the_autopay_item_gets_the_remaining_amount(self):
        log = [row("2026-11-30", "statement", "-80.00"), row("2026-12-01", "event", "30.00")]
        (it,) = self.items(log)
        self.assertEqual((it["date"], it["account"], it["amount"]), ("2026-12-25", "Fake Checking", "50.00"))

    def test_paid_in_full_gives_no_item(self):
        self.assertEqual(self.items([row("2026-11-30", "statement", "-80.00"), row("2026-12-01", "event", "80.00")]), [])

    def test_no_statement_is_still_a_reminder(self):
        (it,) = self.items([])
        self.assertNotIn("amount", it)


class Entry(unittest.TestCase):
    """manual.py --statement-close and the manual_snapshot tool, files in a temp folder."""

    def setUp(self):
        self._d = tempfile.TemporaryDirectory()
        self.addCleanup(self._d.cleanup)
        d = Path(self._d.name)
        self.log = d / "log.csv"
        self.log.write_text(",".join(manual.FIELDS) + "\n")
        (d / "manual.toml").write_text((config.ROOT / "manual.example.toml").read_text(encoding="utf-8"), encoding="utf-8")
        cfg = dict(config.DEFAULTS, cycles={"card": {"close_day": "last", "due_day": 25}})
        for target, name, value in ((manual_store, "LOG_PATH", self.log), (manual_store, "DEFS_PATH", d / "manual.toml")):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(config, "load", return_value=cfg)
        p.start()
        self.addCleanup(p.stop)

    def run_cli(self, *argv):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = manual.main(list(argv))
        return code, buf.getvalue()

    def test_cli_writes_a_statement_row(self):
        code, out = self.run_cli("snapshot", "card", "2026-11-02", "-80.00", "--statement-close", "2026-10-31", "--json")
        self.assertEqual(code, 0, out)
        (r,) = manual.read_log()
        self.assertEqual((r["date"], r["type"], r["amount"]), ("2026-10-31", "statement", "-80.00"))

    def test_cli_bad_close_is_exit_2_and_writes_nothing(self):
        code, out = self.run_cli("snapshot", "card", "2026-11-02", "-80.00", "--statement-close", "2026-10-30", "--json")
        self.assertEqual(code, 2)
        self.assertIn("not a close date", json.loads(out)["error"])
        self.assertEqual(manual.read_log(), [])

    def test_statement_close_only_goes_with_snapshot(self):
        code, _ = self.run_cli("event", "card", "2026-11-02", "5.00", "--statement-close", "2026-10-31")
        self.assertEqual(code, 2)

    def test_tool_is_dry_run_by_default_and_tags_the_source(self):
        res = tools_write.manual_snapshot("card", "2026-11-02", "-80.00", statement_close="2026-10-31")
        self.assertEqual((res["type"], res["saved"]), ("statement", False))
        self.assertEqual(manual.read_log(), [])
        tools_write.manual_snapshot("card", "2026-11-02", "-80.00", statement_close="2026-10-31", dry_run=False)
        self.assertEqual(manual.read_log()[0]["source"], "claude-chat")

    def test_tool_bad_close_is_a_tool_error(self):
        with self.assertRaises(tools.ToolError):
            tools_write.manual_snapshot("card", "2026-11-02", "-80.00", statement_close="2026-10-30")


if __name__ == "__main__":
    unittest.main()
