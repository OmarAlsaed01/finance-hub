"""watch_add / watch_dismiss (watchlist.py, watch_store.py, tools_write.py). Invented data only."""
import argparse
import inspect
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

import autopay
import config
import hub
import manual_store
import raw_store
import rebuild
import scan
import tools
import tools_write
import watch_store
import watchlist
import windows
from tests.fixtures import acct, response, txn

TODAY = date(2026, 11, 25)
T = int(datetime(2026, 11, 25, 12, 0).timestamp())
MANUAL = '[[account]]\nid = "manual_card"\nname = "Fake Manual Card"\ntype = "snapshot"\nkind = "card"\n'


def ts(y, m, d):
    return int(datetime(y, m, d, 12, 0).timestamp())


def ns(command, **kw):
    base = {"add": dict(date=str(TODAY), account="Fake Checking", note="fake bill", amount=None, expires=None),
            "dismiss": dict(id="", reason="paid another way")}[command]
    return argparse.Namespace(**{"command": command, "dry_run": False, "json": True, "source": "test", **base, **kw})


class WatchListTest(unittest.TestCase):
    def setUp(self):
        self._d = tempfile.TemporaryDirectory()
        self.addCleanup(self._d.cleanup)
        d = Path(self._d.name)
        card = acct("c", conn="b1", name="Fake Card", balance="-130.00", txns=[
            txn("1", "-40.00", ts(2026, 10, 20)), txn("2", "-25.00", ts(2026, 11, 10)),
            txn("3", "-70.00", ts(2026, 11, 14)), txn("4", "30.00", ts(2026, 11, 20))])
        accounts = [card, acct("k", conn="b1", name="Fake Checking", balance="500.00"),
                    acct("v", conn="b1", name="Fake Savings", balance="900.00")]
        raw_store.save(d / "raw", T, T - windows.WINDOW, T, "main", None, 200, response(accounts))
        rebuild.rebuild(d / "raw", d / "hub.sqlite")
        (d / "manual.toml").write_text(MANUAL, encoding="utf-8")
        self.log = d / "watch_log.csv"
        self.cfg = dict(config.DEFAULTS, cycles={"b1/c": {"close_day": 10, "due_day": 6, "pay_from": "Fake Checking"}})
        for target, name, value in ((config, "DB_PATH", d / "hub.sqlite"), (config, "ROOT", d),
                                    (manual_store, "LOG_PATH", d / "manual_log.csv"),
                                    (manual_store, "DEFS_PATH", d / "manual.toml"), (watch_store, "LOG_PATH", self.log)):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(config, "load", side_effect=lambda *a: self.cfg)
        p.start()
        self.addCleanup(p.stop)

    def run_(self, command, today=TODAY, **kw):
        return watchlist.execute(ns(command, **kw), today)[0]

    def watch(self, today=TODAY):
        return tools.summary(str(today))["watch"]

    def autopay_id(self):
        return next(w["id"] for w in self.watch() if w["source"] == "cycle")

    # --- add ---
    def test_add_writes_a_signed_item_with_the_resolved_key(self):
        res = self.run_("add", date="2026-12-01", amount="-45.00")
        self.assertEqual((res["id"], res["account"], res["amount"], res["expires"], res["saved"]),
                         ("w-1", "b1/k", "-45.00", "2026-12-08", True))
        row = watch_store.read_log()[0]
        self.assertEqual((row["action"], row["source"], row["note"]), ("add", "test", "fake bill"))
        w = next(w for w in self.watch() if w["id"] == "w-1")
        self.assertEqual((w["source"], w["amount"], w["status"]), ("watch_log", "-45.00", "pending"))

    def test_dry_run_saves_nothing(self):
        res = self.run_("add", dry_run=True)
        self.assertEqual((res["id"], res["saved"]), ("w-1", False))
        self.assertFalse(self.log.exists())

    def test_ids_count_up(self):
        self.run_("add", date="2026-11-26")
        self.assertEqual(self.run_("add", date="2026-11-27")["id"], "w-2")

    def test_account_must_match_exactly_one(self):
        for text in ("Fake", "nope", ""):
            with self.assertRaises(watchlist.UsageError):
                self.run_("add", account=text)
        self.assertEqual(self.run_("add", account="manual_card")["account"], "manual_card")
        self.assertEqual(self.run_("add", account="b1/v", date="2026-11-26")["account"], "b1/v")

    def test_date_window_and_expires(self):
        self.assertTrue(self.run_("add", date=str(TODAY - timedelta(days=7)))["saved"])
        self.assertTrue(self.run_("add", date=str(TODAY + timedelta(days=400)))["saved"])
        for bad in (dict(date=str(TODAY - timedelta(days=8))), dict(date=str(TODAY + timedelta(days=401))),
                    dict(date="2026-12-01", expires="2026-11-30")):
            with self.assertRaises(watchlist.UsageError):
                self.run_("add", **bad)

    def test_note_is_cleaned_and_short(self):
        self.assertEqual(self.run_("add", note="fake\u200b  bill\x07")["note"], "fake bill")
        for bad in ("", "\u200b", "x" * 61):
            with self.assertRaises(watchlist.UsageError):
                self.run_("add", date="2026-11-26", note=bad)

    def test_amount_zero_is_refused(self):
        with self.assertRaises(watchlist.UsageError):
            self.run_("add", amount="0.00")

    def test_duplicate_of_an_open_log_item(self):
        self.run_("add", date="2026-12-01", amount="-45.00")
        res = self.run_("add", date="2026-12-01", amount="45.00", account="b1/k", note="again")
        self.assertEqual((res["duplicate_of"], res["saved"]), ("w-1", False))
        self.assertEqual(len(watch_store.read_log()), 1)

    def test_duplicate_of_an_autopay_item(self):
        res = self.run_("add", date="2026-12-06", amount="-60.00")
        self.assertEqual(res["duplicate_of"], self.autopay_id())

    def test_at_most_fifty_open(self):
        for i in range(watchlist.MAX_OPEN):
            watch_store.append({"id": f"w-{i + 1}", "action": "add", "date": "2026-12-01", "account": "b1/v",
                                "note": "fake", "source": "test"})
        with self.assertRaises(watchlist.UsageError):
            self.run_("add", date="2026-12-02")
        self.run_("dismiss", id="w-1")
        self.assertEqual(self.run_("add", date="2026-12-02")["id"], "w-51")

    # --- dismiss ---
    def test_dismiss_a_log_item(self):
        self.run_("add")
        prev = self.run_("dismiss", id="w-1", dry_run=True)
        self.assertEqual((prev["item"]["note"], prev["saved"]), ("fake bill", False))
        self.assertIn("w-1", [w["id"] for w in self.watch()])
        self.run_("dismiss", id="w-1")
        self.assertNotIn("w-1", [w["id"] for w in self.watch()])
        with self.assertRaisesRegex(watchlist.UsageError, "already dismissed"):
            self.run_("dismiss", id="w-1")

    def test_dismiss_an_unknown_id_fails(self):
        with self.assertRaises(watchlist.UsageError):
            self.run_("dismiss", id="w-9")

    def test_dismiss_an_autopay_item_lasts_one_statement(self):
        cid = self.autopay_id()
        self.run_("dismiss", id=cid, reason="paid it by hand")
        self.assertFalse([w for w in self.watch() if w["source"] == "cycle"])
        later = [w for w in self.watch(date(2026, 12, 13)) if w["source"] == "cycle"]
        self.assertEqual(len(later), 1)
        self.assertNotEqual(later[0]["id"], cid)

    def test_dismiss_a_watch_toml_item(self):
        (config.ROOT / "watch.toml").write_text('[[item]]\ndate = 2026-11-28\naccount = "Fake Savings"\n'
                                                'note = "fake reminder"\n', encoding="utf-8")
        tid = next(w["id"] for w in self.watch() if w["source"] == "watch.toml")
        self.assertTrue(tid.startswith("t-"))
        self.run_("dismiss", id=tid)
        self.assertFalse([w for w in self.watch() if w["source"] == "watch.toml"])

    def test_reason_is_required(self):
        self.run_("add")
        with self.assertRaises(watchlist.UsageError):
            self.run_("dismiss", id="w-1", reason=" ")

    # --- reading it ---
    def test_every_summary_item_has_an_id_without_account_text(self):
        self.run_("add")
        for w in self.watch():
            self.assertRegex(w["id"], r"^(w-\d+|[tc]-[0-9a-f]{8})$")

    def test_a_dismissed_hand_item_does_not_hide_the_autopay(self):
        self.run_("add", date="2026-12-06", note="typed in")   # same date and account: covers the autopay
        self.assertFalse([w for w in self.watch() if w["source"] == "cycle"])
        self.run_("dismiss", id="w-1")
        self.assertTrue([w for w in self.watch() if w["source"] == "cycle"])

    def test_health_sees_log_items_and_dismisses(self):
        self.run_("add", note="fake health item")
        self.run_("dismiss", id=self.autopay_id())
        con = tools._db().__enter__()
        try:
            items = autopay.watch_items(con, self.cfg, {}, [], [], TODAY, watch_store.read_log())
        finally:
            con.close()
        self.assertEqual([i.get("source") for i in items], ["watch_log"])

    def test_summary_text_shows_ids(self):
        self.run_("add")
        self.assertIn("[w-1]", hub.as_text(tools.summary(str(TODAY))))

    # --- tools ---
    def test_tools_default_to_dry_run_and_force_the_source(self):
        today = date.today()
        res = tools_write.watch_add(str(today), "Fake Checking", "fake bill")
        self.assertFalse(res["saved"])
        self.assertFalse(self.log.exists())
        tools_write.watch_add(str(today), "Fake Checking", "fake bill", dry_run=False)
        self.assertEqual(watch_store.read_log()[0]["source"], tools.SOURCE)
        for fn in (tools_write.watch_add, tools_write.watch_dismiss):
            self.assertNotIn("source", inspect.signature(fn).parameters)

    def test_tool_errors_are_clear(self):
        for call in (lambda: tools_write.watch_add("12/01/2026", "Fake Checking", "x"),
                     lambda: tools_write.watch_add(str(date.today()), "Fake Checking", "x", amount="lots"),
                     lambda: tools_write.watch_add(str(date.today()), "nope", "x"),
                     lambda: tools_write.watch_dismiss("w-7", "x")):
            with self.assertRaises(tools.ToolError):
                call()

    def test_cli_json(self):
        with mock.patch("sys.stdout") as out:
            code = watchlist.main(["add", str(date.today()), "manual_card", "--note", "fake", "--dry-run", "--json"])
        self.assertEqual(code, 0)
        self.assertIn('"saved": false', "".join(c.args[0] for c in out.write.call_args_list))

    def test_scan_knows_watch_log_amounts(self):
        self.run_("add", amount="-45.67")
        self.assertIn("45.67", scan.manual_amounts())

    def test_code_never_writes_watch_toml(self):
        for mod in (watchlist, watch_store, tools_write):
            src = inspect.getsource(mod)
            self.assertNotIn('open(config.ROOT / "watch.toml"', src)
            self.assertNotIn("tomllib", src)


class StoreTest(unittest.TestCase):
    def test_ids_are_stable_and_hide_the_account(self):
        it = {"date": "2026-11-28", "account": "Fake Checking", "amount": "12.34", "note": "x"}
        self.assertEqual(watch_store.toml_id(it), watch_store.toml_id(dict(it)))
        self.assertNotIn("Fake", watch_store.toml_id(it))
        self.assertNotEqual(watch_store.cycle_id("b1/c", "2026-11-10"), watch_store.cycle_id("b1/c", "2026-12-10"))
        self.assertNotIn("b1", watch_store.cycle_id("b1/c", "2026-11-10"))

    def test_log_items_drop_dismissed(self):
        rows = [{"id": "w-1", "action": "add", "date": "2026-12-01", "account": "b1/k", "amount": "-1.00"},
                {"id": "w-2", "action": "add", "date": "2026-12-02", "account": "b1/k", "amount": ""},
                {"id": "", "action": "dismiss", "target": "w-1"}]
        items = watch_store.log_items(rows)
        self.assertEqual([i["id"] for i in items], ["w-2"])
        self.assertNotIn("amount", items[0])
        self.assertEqual(watch_store.next_id(rows), "w-3")


if __name__ == "__main__":
    unittest.main()
