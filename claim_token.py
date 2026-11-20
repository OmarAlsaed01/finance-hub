"""One-time: turn a SimpleFIN Setup Token into a saved Access URL.

Run this yourself in a terminal:  python claim_token.py
The token is typed at a hidden prompt. It is never echoed, logged or stored;
only the Access URL it returns is saved (encrypted, via secret_store).
"""
import argparse
import base64
import binascii
import getpass
import sys
import urllib.parse

import config
import secret_store
import simplefin_client


class ClaimError(Exception):
    pass


def decode_setup_token(token: str) -> str:
    """A Setup Token is just a Base64-encoded claim URL."""
    token = "".join(token.split())  # pasted tokens often carry stray whitespace
    try:
        url = base64.b64decode(token + "=" * (-len(token) % 4), validate=True).decode()
    except (binascii.Error, UnicodeDecodeError):
        raise ClaimError("That does not look like a Setup Token (not valid Base64).") from None
    if urllib.parse.urlsplit(url).scheme != "https":
        raise ClaimError("The token does not decode to an https claim URL.")
    return url


def claim(claim_url: str, send=simplefin_client.send) -> str:
    """POST to the claim URL. Returns the Access URL. `send` is replaceable for tests."""
    try:
        status, body = send(claim_url, "POST")
    except simplefin_client.ClientError as e:
        raise ClaimError(str(e)) from None
    if status == 403:
        raise ClaimError(
            "403: this token was already used, or someone else claimed it. "
            "Treat it as possibly stolen: in SimpleFIN Bridge disable that app "
            "connection, create a new one, and try again.")
    if status != 200:
        raise ClaimError(f"Claim failed with HTTP {status}.")
    access_url = body.decode("utf-8", "replace").strip()
    simplefin_client.split_access_url(access_url)  # checks shape, raises without printing
    return access_url


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--replace", action="store_true",
                    help="overwrite an Access URL that is already saved")
    args = ap.parse_args(argv)
    if config.SECRET_PATH.exists() and not args.replace:
        print("An Access URL is already saved. Use --replace only if you made a new token.")
        return 1
    try:
        url = claim(decode_setup_token(getpass.getpass("Setup Token (hidden): ")))
    except ClaimError as e:
        print(e)
        return 1
    secret_store.save(config.SECRET_PATH, url)
    host = urllib.parse.urlsplit(url).hostname
    print(f"Claimed. Access URL saved (encrypted) for {host}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
