import sys
import tempfile
import unittest
from pathlib import Path

import secret_store

FAKE = "https://fakeuser:fakepass@bridge.example.test/simplefin"


@unittest.skipUnless(sys.platform == "win32", "DPAPI is Windows only")
class SecretStoreTest(unittest.TestCase):
    def test_round_trip_and_not_plaintext(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "s.dpapi"
            secret_store.save(p, FAKE)
            self.assertEqual(secret_store.load(p), FAKE)
            raw = p.read_bytes()
            self.assertNotIn(b"fakepass", raw)

    def test_missing_file_message_has_no_secret(self):
        with self.assertRaises(FileNotFoundError):
            secret_store.load(Path(tempfile.gettempdir()) / "nope-finance-hub.dpapi")


if __name__ == "__main__":
    unittest.main()
