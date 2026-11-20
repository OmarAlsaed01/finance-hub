<div align="center">

# 🏦 Finance Hub

**A read-only, local copy of your bank data that Claude can answer questions from.**

Pulls balances and transactions from SimpleFIN once a day, keeps every response forever, and builds a SQLite cache from them.

![Type](https://img.shields.io/badge/type-local%20tool-d97757)
![Version](https://img.shields.io/badge/version-0.1a-blue)
![License](https://img.shields.io/badge/license-private-lightgrey)

</div>

---

## Why

Nothing in this project can move money. It only reads. The raw files from SimpleFIN are the permanent record, and the database is a cache that can always be rebuilt from them.

- **Raw first.** Every response is saved byte for byte before anything parses it.
- **One writer.** Only `rebuild.py` writes `hub.sqlite`, so the cache always matches the raw files.
- **Secrets stay local.** The Access URL is encrypted with Windows DPAPI and never printed or logged.
- **Standard library only.** No packages in part 1a. Python 3.11 or later.

This is part 1a (the local mirror). Part 1b (three read-only MCP tools behind a gateway) comes later. The design lives in `finance-hub-spec-v3.md` in the `docs` folder next to this one, with v1 and v2 as reference.

## Data flow

```
 Setup Token (typed once, hidden prompt)
        │  claim_token.py
        ▼
 Access URL ──► secret.dpapi (encrypted, this PC and user only)
        │  secret_store.py
        ▼
 pull.py ──► simplefin_client.py ──► SimpleFIN Bridge
   │                                      │
   │  response bytes, untouched           │
   ▼                                      │
 raw/<time>.json + raw/<time>.meta.json ◄─┘     (kept forever)
   │
   │  rebuild.py (every raw file, ordered by the window it covers)
   ▼
 hub.sqlite   (cache: pulls, accounts, balances, transactions ...)
   │
   ▼
 report.py    (first-pull report)
```

One run of `pull.py`, step by step:

1. `windows.py` plans the request: always the last 45 days (SimpleFIN filters on transaction date, and some charges post weeks later). It adds an older 45-day window only to recover an account whose last good pull is too old.
2. `simplefin_client.py` sends one GET and returns the status and raw bytes.
3. `raw_store.py` saves them as `raw/<time>.json` plus a `.meta.json` (window, status, request type, account filter). Failed responses are saved too.
4. `rebuild.py` rebuilds `hub.sqlite` from all raw files.
5. Any account without a good older-window pull yet (a new account) gets one follow-up request for the older 45 days, saved and rebuilt the same way.

## 📦 Install

```powershell
python --version        # needs 3.11 or later
python -m unittest      # all tests use invented data, no network
copy config.example.toml config.toml
python claim_token.py   # paste the Setup Token at the hidden prompt
python pull.py --backfill --dry-run   # shows the requests, sends nothing
python pull.py --backfill             # first run: two 45-day windows (about 90 days)
python report.py
```

The Setup Token comes from SimpleFIN Bridge: My account, then New app connection. A 403 on claim means the token was already used or may be compromised: disable that app connection and make a new one.

Scheduled tasks (read the script first):

```powershell
powershell -ExecutionPolicy Bypass -File .\install_tasks.ps1
```

## 🧭 Usage

| Command | What it does |
|---|---|
| `python pull.py` | Daily pull plus follow-ups for accounts that need a backfill |
| `python pull.py --if-stale` | Same, only if the last good pull is over 20 hours old (logon task) |
| `python pull.py --backfill` | First run: two 45-day windows, which is all SimpleFIN keeps |
| `python pull.py --dry-run` | Prints the request it would make, sends and saves nothing |
| `python rebuild.py` | Rebuilds `hub.sqlite` from `raw/` |
| `python rebuild.py --check` | Rebuilds into a temp file and compares with `hub.sqlite`, row by row |
| `python report.py` | Per-account report: kind, available balance, pending rows, signs, history range, errors |
| `python backup.py` | Copies new `raw/` files and `config.toml` to `backup_dir` |
| `python scan.py` | Checks what git would commit for personal data (`--staged`, `--history` for the hooks) |

## Files

| File | Job |
|---|---|
| `config.py` | Paths and settings. `config.toml` is optional and git-ignored. |
| `secret_store.py` | Encrypt and decrypt the Access URL with Windows DPAPI. |
| `claim_token.py` | One-time: Setup Token in, saved Access URL out. |
| `simplefin_client.py` | The only file that uses the network. No redirects, no secrets in errors, its own User-Agent (Cloudflare blocks Python's default). |
| `raw_store.py` | Writes and lists raw files. Counts requests in the last 24 hours. |
| `windows.py` | Decides what to request: window start, which accounts still need a backfill. |
| `pull.py` | The scheduled job. Owns the request budget. |
| `parse_response.py` | Pure helpers: cents from `Decimal`, cleaned text, which errors apply to which account. |
| `rebuild.py` | The only writer of `hub.sqlite`. Has `--check`. |
| `schema.sql` | Every table, one comment per column. |
| `clean_text.py` | Removes invisible characters, collapses spaces, cuts to 80. |
| `report.py` | The first-pull report and the possible-duplicate check. |
| `backup.py` | Weekly copy of `raw/` and `config.toml`. |
| `install_tasks.ps1` | Registers the `FinanceHub-` scheduled tasks. |
| `scan.py` | Personal-data scan. Fixed patterns plus real names and ids read live from the local database, so no real value is stored in the repo. |

## Rules the code keeps

- A pull is good for an account only if that account is in the response and no error applies to it. An error naming no account applies to all of them, unless its code is a known notice (`gen.api`).
- Every request covers at most 45 days, SimpleFIN's recommended range.
- Pulls are ordered by `window_end`, then `pulled_at`, then file name. A backfill fetches old windows last, and they must not count as the newest pull.
- A pending row missing from its own account's newest good pull is deleted. Posted rows are never deleted.
- At most 8 requests in any rolling 24 hours, counted from the raw meta files. Tests never call the live API.
- Money is integer cents. Signs are exactly as SimpleFIN sends them: positive means money into the account.

## 🕳️ Known gaps

- No account type from SimpleFIN. Set `kind` per account in `config.toml`; `ignore` hides an account.
- A re-linked institution may get new ids. `report.py` flags a possible duplicate; nothing is merged.
- Part 1b (MCP server and gateway) is not built.
- Any program running as your Windows user can decrypt the secret file.

## 🛠️ Development

```powershell
python -m unittest -v
```

Plain Python, one job per file, comments explain why. No dependencies without asking first.

The git hooks in `.git/hooks` run `scan.py` before every commit and push. They are not part of the repo, so recreate them on a new clone:

```powershell
Set-Content .git/hooks/pre-commit "#!/bin/sh`nexec python scan.py --staged"
Set-Content .git/hooks/pre-push "#!/bin/sh`nexec python scan.py --history"
```
