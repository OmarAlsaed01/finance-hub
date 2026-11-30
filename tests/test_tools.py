"""The connector's tool logic (tools.py), on invented data in a temp folder."""
import inspect
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import config
import manual
import manual_store
import tools
import tools_write

EXAMPLE = config.ROOT / "manual.example.toml"


class ToolsTest(unittest.TestCase):
    def setUp(self):
        self._d = tempfile.TemporaryDirectory()
        self.addCleanup(self._d.cleanup)
        d = Path(self._d.name)
        self.log = d / "log.csv"
        self.log.write_text(",".join(manual.FIELDS) + "\n2026-11-20,hsa,trueup,500.02,,,manual\n")
        (d / "manual.toml").write_text(EXAMPLE.read_text(encoding="utf-8"), encoding="utf-8")
        for target, name, value in ((manual_store, "LOG_PATH", self.log), (manual_store, "DEFS_PATH", d / "manual.toml"),
                                    (config, "DB_PATH", d / "missing.sqlite"), (config, "ROOT", d)):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(config, "load", return_value=dict(config.DEFAULTS))
        p.start()
        self.addCleanup(p.stop)

    def test_dry_run_is_the_default(self):
        before = self.log.read_text()
        res = tools_write.manual_event("hsa", "2026-12-02", "5.00", note="top-up")
        self.assertFalse(res["saved"])
        self.assertEqual(self.log.read_text(), before)

    def test_real_write_is_tagged_claude_chat(self):
        tools_write.manual_event("hsa", "2026-12-02", "5.00", dry_run=False)
        self.assertEqual(manual.read_log()[-1]["source"], "claude-chat")

    def test_source_is_not_a_tool_input(self):
        for fn in (tools_write.manual_trueup, tools_write.manual_snapshot, tools_write.manual_event):
            self.assertNotIn("source", inspect.signature(fn).parameters)

    def test_trueup_needs_the_deposit_answer(self):
        q = tools_write.manual_trueup("hsa", "2026-12-01", "600.02")
        self.assertEqual((q["needs_answer"], q["saved"]), (True, False))
        self.assertEqual(q["deposits"], [{"date": "2026-11-27", "amount": "100.00"}])
        self.assertIn('posted=["YYYY-MM-DD"', q["how_to_answer"])
        self.assertNotIn("--posted", q["how_to_answer"])
        res = tools_write.manual_trueup("hsa", "2026-12-01", "600.02", posted=["2026-11-27"])
        self.assertEqual((res["drift"], res["saved"]), ("0.00", False))

    def test_bad_inputs_are_clear_errors(self):
        for call in (lambda: tools.manual_show("12/01/2026"),
                     lambda: tools_write.manual_event("hsa", "2026-12-02", "lots"),
                     lambda: tools_write.manual_event("nope", "2026-12-02", "1.00")):
            with self.assertRaises(tools.ToolError):
                call()

    def test_reads(self):
        self.assertTrue(any(a["id"] == "hsa" for a in tools.manual_show("2026-12-31")))
        self.assertIn("all_passed", tools.manual_check())
        s = tools.summary("2026-12-01")  # no database yet: manual accounts only
        self.assertEqual({a["source"] for a in s["accounts"]}, {"estimated", "snapshot"})

    def test_runway_without_a_database(self):
        r = tools.runway(5, "2026-12-01")
        self.assertEqual((len(r["days"]), r["variable_spend"]), (5, None))
        for bad in ((0, None), (121, None), (30, "soon")):
            with self.assertRaises(tools.ToolError):
                tools.runway(*bad)


if __name__ == "__main__":
    unittest.main()
