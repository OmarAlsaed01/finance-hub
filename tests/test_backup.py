import tempfile
import unittest
from pathlib import Path

import backup


class BackupTest(unittest.TestCase):
    def test_copies_new_raw_files_and_config_but_never_the_secret(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            raw = d / "raw"
            raw.mkdir()
            (raw / "a.json").write_text("{}")
            (raw / "a.meta.json").write_text("{}")
            (d / "config.toml").write_text("x = 1")
            (d / "secret.dpapi").write_bytes(b"secret")
            dest = d / "bk"
            self.assertEqual(backup.backup(raw, d / "config.toml", dest), 2)
            self.assertEqual(sorted(p.name for p in (dest / "raw").iterdir()), ["a.json", "a.meta.json"])
            self.assertTrue((dest / "config.toml").exists())
            self.assertFalse((dest / "secret.dpapi").exists())

    def test_second_run_copies_only_what_is_new_and_never_overwrites(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            raw = d / "raw"
            raw.mkdir()
            (raw / "a.json").write_text("one")
            dest = d / "bk"
            backup.backup(raw, d / "none.toml", dest)
            (raw / "a.json").write_text("changed")  # should never happen, but must not clobber the backup
            (raw / "b.json").write_text("two")
            self.assertEqual(backup.backup(raw, d / "none.toml", dest), 1)
            self.assertEqual((dest / "raw" / "a.json").read_text(), "one")


if __name__ == "__main__":
    unittest.main()
