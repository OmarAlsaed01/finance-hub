"""Scan what git would commit or push for personal data. Exits 1 on any hit.

  python scan.py            files git would commit (tracked + untracked, not ignored)
  python scan.py --staged   only what is staged (the pre-commit hook)
  python scan.py --history  every commit's changes (the pre-push hook)

Two kinds of rules:
- fixed patterns (MX ids, a Gmail address, Windows user paths), written so this
  file never matches itself;
- live rules read from the local hub.sqlite at scan time: real account and
  institution names, last-4 digits and SimpleFIN ids. The real values are never
  stored in this file, so the scanner itself is safe to commit.
Hits are printed as file:line and rule name only, never the matched text.
"""
import getpass
import re
import sqlite3
import subprocess
import sys

import config

FIXED = {
    "MX member id": r"MX-[M]BR-",
    "MX account id": r"[A]CT-[0-9a-f]{8}-[0-9a-f]{4}",
    "Gmail address": r"@[g]mail\.com",
    "Windows user path": r"[A-Za-z]:[\\/]+[U]sers[\\/]+",
}


def live_rules(db_path=config.DB_PATH):
    """Real values from the local database, as regexes. Empty if there is no database."""
    if not db_path.exists():
        return {}
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        names = [r[0] for r in con.execute("SELECT name FROM accounts UNION SELECT name FROM connections")]
        banks = [r[0] for r in con.execute("SELECT name FROM connections")]
        ids = [i for r in con.execute("SELECT conn_id, account_id FROM accounts") for i in r]
    finally:
        con.close()
    rules = {}
    for n in names:
        if len(n) >= 4:
            rules[f"real name #{len(rules)}"] = re.escape(n)
    # An institution's first word alone ("Example" from "Example Bank") names it too.
    firsts = {b.split()[0] for b in banks if b.split() and len(b.split()[0]) >= 4}
    for n in sorted(set(short_names(names + manual_names())) | firsts):
        rules[f"real short name #{len(rules)}"] = rf"(?-i:\b{re.escape(n)}\b)"
    for n in names:
        for last4 in re.findall(r"(?<!\d)(\d{4})(?!\d)", n):  # "(1234)" or "**1234" in names
            rules[f"real last-4 #{len(rules)}"] = rf"(?<!\d){last4}(?!\d)"
    for i in ids:
        if len(i) >= 6:
            rules[f"real SimpleFIN id #{len(rules)}"] = re.escape(i)
    for amount in manual_amounts():
        rules[f"real manual amount #{len(rules)}"] = rf"(?<![\d.]){re.escape(amount)}(?!\d)"
    user = getpass.getuser()
    if len(user) >= 4:
        rules["Windows username"] = rf"\b{re.escape(user)}\b"
    return rules


def short_names(names):
    """Each name without its "(1234)" or "...1234" suffix: a docstring that says "SOME CHECKING"
    leaks as much as "SOME CHECKING (1234)". Only names of two or more words, matched with their
    exact case, so generic words ("Crypto", "individual") in prose don't count as hits."""
    out = {re.sub(r"[\s(.*#x-]*\d{4}\)?\s*$", "", n).strip() for n in names}
    return sorted(n for n in out if len(n.split()) >= 2)


def manual_names():
    """Names of the accounts SimpleFIN can't see, from the git-ignored manual.toml."""
    import manual  # local import, as in manual_amounts
    return [str(a["name"]) for a in manual.load_defs().values() if a.get("name")]


def manual_amounts():
    """Real balances from the git-ignored manual files: true-up, snapshot and event amounts,
    `expect` balances and watch_log.csv amounts. Signs are dropped so '-12.34' and '12.34' both match."""
    import manual  # local imports: the scanner should still run if these files are missing
    import watch_store
    found = {r["amount"].lstrip("-") for r in manual.read_log() + watch_store.read_log() if r.get("amount")}
    for acct in manual.load_defs().values():
        found |= {str(e["balance"]).lstrip("-") for e in acct.get("expect", [])}
    # Real vested shares (e.g. a 401k's) from config.toml are just as personal as balances.
    found |= {str(s["vested_pct"]) for s in (config.load().get("accounts") or {}).values() if s.get("vested_pct")}
    return sorted(a for a in found if "." in a)  # whole numbers like 150 would match too much


def find(text, rules):
    """[(line_number, rule_name)] for every rule that matches a line."""
    compiled = [(name, re.compile(rx, re.IGNORECASE)) for name, rx in rules.items()]
    return [(no, name) for no, line in enumerate(text.splitlines(), 1)
            for name, rx in compiled if rx.search(line)]


def _git(*args):
    return subprocess.run(["git", *args], cwd=config.ROOT, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", check=True).stdout


def sources(mode):
    """(label, text) pairs to scan."""
    if mode == "--staged":
        # Only what the commit adds: a line being removed (e.g. a leak being scrubbed) is no leak.
        diff = _git("diff", "--cached", "--unified=0").splitlines()
        yield "staged changes", "\n".join(l for l in diff if not (l.startswith("-") and not l.startswith("---")))
    elif mode == "--history":
        yield "commit history", _git("log", "-p", "--all", "--format=commit %H%n%an <%ae>%n%B")
    else:
        for path in _git("ls-files", "-c", "-o", "--exclude-standard").splitlines():
            try:
                yield path, (config.ROOT / path).read_text(encoding="utf-8")
            except (UnicodeDecodeError, FileNotFoundError):
                continue


def main(argv=None):
    mode = (argv or sys.argv[1:] or [""])[0]
    rules = {**FIXED, **live_rules()}
    hits = [(label, no, name) for label, text in sources(mode) for no, name in find(text, rules)]
    for label, no, name in hits:
        print(f"{label}:{no}: {name}")
    print(f"scan: {len(hits)} hit(s) with {len(rules)} rules." + ("" if hits else " Clean."))
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
