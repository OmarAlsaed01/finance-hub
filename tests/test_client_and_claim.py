import base64
import http.server
import threading
import unittest
from unittest import mock

import claim_token
import simplefin_client as sc

FAKE_ACCESS = "https://fakeuser:fakepass@bridge.example.test/simplefin"


class _Handler(http.server.BaseHTTPRequestHandler):
    seen_auth = []

    def do_GET(self):
        _Handler.seen_auth.append(self.headers.get("Authorization"))
        if self.path.startswith("/redir"):
            self.send_response(302)
            self.send_header("Location", "http://127.0.0.1:1/elsewhere")
            self.end_headers()
        else:
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

    def log_message(self, *a):
        pass


class ClientTest(unittest.TestCase):
    def test_split_access_url_hides_credentials_in_url(self):
        base, auth = sc.split_access_url(FAKE_ACCESS)
        self.assertEqual(base, "https://bridge.example.test/simplefin")
        self.assertNotIn("fakepass", base)
        self.assertEqual(base64.b64decode(auth.split()[1]), b"fakeuser:fakepass")

    def test_rejects_non_https_or_no_credentials(self):
        for bad in ("http://u:p@h.test/x", "https://h.test/x"):
            with self.assertRaises(sc.ClientError):
                sc.split_access_url(bad)

    def test_fetch_accounts_builds_expected_request(self):
        with mock.patch.object(sc, "send", return_value=(200, b"{}")) as m:
            sc.fetch_accounts(FAKE_ACCESS, 100, 200, accounts=["acct-9"])
        url, method, headers = m.call_args.args
        self.assertTrue(url.startswith("https://bridge.example.test/simplefin/accounts?"))
        for piece in ("version=2", "pending=1", "start-date=100", "end-date=200", "account=acct-9"):
            self.assertIn(piece, url)
        self.assertNotIn("fakepass", url)
        self.assertIn("Authorization", headers)

    def test_redirects_are_not_followed(self):
        srv = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            status, _ = sc.send(f"http://127.0.0.1:{srv.server_port}/redir")
            self.assertEqual(status, 302)
            self.assertEqual(len(_Handler.seen_auth), 1)  # no second hop
        finally:
            srv.shutdown()
            srv.server_close()

    def test_sends_own_user_agent_not_python_urllib(self):
        seen = []

        class H(_Handler):
            def do_GET(self):
                seen.append(self.headers.get("User-Agent"))
                super().do_GET()

        srv = http.server.HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            sc.send(f"http://127.0.0.1:{srv.server_port}/ok")
            self.assertEqual(seen, ["finance-hub/0.1"])
        finally:
            srv.shutdown()
            srv.server_close()

    def test_network_error_has_no_url_in_message(self):
        with self.assertRaises(sc.ClientError) as cm:
            sc.send("http://fakeuser:fakepass@127.0.0.1:1/x", timeout=2)
        self.assertNotIn("fakepass", str(cm.exception))
        self.assertIsNone(cm.exception.__cause__)


class ClaimTest(unittest.TestCase):
    def test_decode_round_trip_with_padding_and_whitespace(self):
        url = "https://bridge.example.test/simplefin/claim/FAKE123"
        tok = base64.b64encode(url.encode()).decode().rstrip("=")
        self.assertEqual(claim_token.decode_setup_token(f" {tok}\n"), url)

    def test_decode_rejects_garbage_and_non_https(self):
        for bad in ("!!!", base64.b64encode(b"http://x.test/c").decode()):
            with self.assertRaises(claim_token.ClaimError):
                claim_token.decode_setup_token(bad)

    def test_claim_success_returns_access_url(self):
        got = claim_token.claim("https://x.test/c", send=lambda *a: (200, FAKE_ACCESS.encode()))
        self.assertEqual(got, FAKE_ACCESS)

    def test_403_says_used_or_compromised(self):
        with self.assertRaises(claim_token.ClaimError) as cm:
            claim_token.claim("https://x.test/c", send=lambda *a: (403, b""))
        self.assertIn("already used", str(cm.exception))
        self.assertIn("stolen", str(cm.exception))

    def test_bad_body_error_does_not_echo_body(self):
        with self.assertRaises(sc.ClientError) as cm:
            claim_token.claim("https://x.test/c", send=lambda *a: (200, b"http://u:SECRETBIT@h.test"))
        self.assertNotIn("SECRETBIT", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
