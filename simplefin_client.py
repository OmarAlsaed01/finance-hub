"""The only file that talks to the network. No parsing, no saving.

Rules this file enforces:
- The Access URL is a secret. It is split into a clean URL and a Basic Auth
  header, and never appears in a message, log line or exception text.
- Redirects are refused. Python would otherwise resend our Authorization
  header to whatever host a redirect points at.
"""
import base64
import urllib.error
import urllib.parse
import urllib.request


class ClientError(Exception):
    """Network-level failure. The message never contains a URL."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # urllib then raises HTTPError (3xx) and we return its status


_opener = urllib.request.build_opener(_NoRedirect)


def send(url: str, method: str = "GET", headers: dict | None = None, timeout: int = 60):
    """Make one HTTP call. Returns (status, body_bytes). Non-2xx is not an error here."""
    # SimpleFIN sits behind Cloudflare, which rejects Python's default
    # "Python-urllib" User-Agent with a 403 (error 1010). Send our own name.
    headers = {"User-Agent": "finance-hub/0.1", **(headers or {})}
    req = urllib.request.Request(url, method=method, headers=headers)
    if method == "POST":
        req.data = b""  # SimpleFIN's claim is an empty POST
    try:
        with _opener.open(req, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except Exception as e:
        # str(e) can contain the URL, so report only the exception class.
        raise ClientError(f"network error: {type(e).__name__}") from None


def split_access_url(access_url: str):
    """Return (clean_base_url, auth_header_value). Needs https and credentials."""
    parts = urllib.parse.urlsplit(access_url)
    if parts.scheme != "https" or not parts.username or parts.password is None:
        raise ClientError("Access URL is not an https URL with credentials")
    user = urllib.parse.unquote(parts.username)
    password = urllib.parse.unquote(parts.password)
    netloc = parts.hostname + (f":{parts.port}" if parts.port else "")
    base = f"https://{netloc}{parts.path.rstrip('/')}"
    token = base64.b64encode(f"{user}:{password}".encode()).decode()
    return base, f"Basic {token}"


def accounts_query(start: int, end: int, accounts=None) -> str:
    """The path and query for GET /accounts. Holds no secret, so --dry-run can print it."""
    params = [("version", "2"), ("pending", "1"),
              ("start-date", str(int(start))), ("end-date", str(int(end)))]
    params += [("account", a) for a in (accounts or [])]
    return f"/accounts?{urllib.parse.urlencode(params)}"


def fetch_accounts(access_url: str, start: int, end: int, accounts=None):
    """GET /accounts for [start, end) in epoch seconds. Returns (status, raw_bytes).

    `accounts` limits the response to those account ids (one request each);
    SimpleFIN counts account-filtered requests against their own quota.
    """
    base, auth = split_access_url(access_url)
    return send(base + accounts_query(start, end, accounts), "GET", {"Authorization": auth})
