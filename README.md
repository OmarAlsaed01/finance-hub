<div align="center">

# 🏦 Finance Hub

**A read-only, local copy of your bank data that Claude can answer questions from.**

Pulls balances and transactions from SimpleFIN once a day, keeps every response forever, and builds a SQLite cache from them.

![Type](https://img.shields.io/badge/type-local%20tool-d97757)
![Version](https://img.shields.io/badge/version-0.1a-blue)
![License](https://img.shields.io/badge/license-MIT-green)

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
| `python health.py` | Writes `logs/health.md` (also runs after every pull) |
| `python manual.py show` | Estimated balances of accounts SimpleFIN can't see |
| `python manual.py trueup <acct> <date> <amount> --posted <date>` | Record an actual balance; prints the drift. Use `--none-posted` / `--all-posted` instead of `--posted` as fits |
| `python manual.py snapshot <acct> <date> <amount>` | Record a snapshot (for example a card balance) |
| `python manual.py event <acct> <date> <amount> [note]` | A one-off flow (top-up, transfer, Daily Cash) |
| `python manual.py check` | Checks the `expect` lines in `manual.toml` |
| `python watchlist.py add <date> <account> --note TEXT [--amount A] [--expires D]` | Add a watch item (amount signed: positive = money in) to `watch_log.csv` |
| `python watchlist.py dismiss <id> --reason TEXT` | Drop a watch item by its id from the summary (`w-`, `t-` or `c-`) |
| `python hub.py summary [--json]` | Read-only: every balance with its as-of date and source (synced, estimated, snapshot), a totals block (net worth, cash, cards owed, invested, pending out), vested balances where set, plus the watch list |
| `python runway.py [--days 90] [--date D] [--json]` | Read-only: checking projected day by day, its low point, days below the floor, free cash, burn and runway months |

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
| `registry.py` | Per-account `kind` and `status` (active, dormant, excluded) from `config.toml`. |
| `manual_model.py` | Math for accounts SimpleFIN can't see: schedules, true-ups, daily-compounded interest, drift. Pure `Decimal`. |
| `manual.py` | Command line for those accounts. Reads `manual.toml`, appends to `manual_log.csv` (both git-ignored). |
| `watch.py` | Expected transactions from `watch.toml` (git-ignored, your hand file): seen, pending, not yet seen, missed. |
| `watch_store.py` | `watch_log.csv` (git-ignored, append-only): watch items added and dismissed by `watchlist.py`, and the stable ids every watch item carries. |
| `watchlist.py` | Command line for `watch_add` / `watch_dismiss`: the only writer of `watch_log.csv`. Code never writes `watch.toml`. |
| `health.py` | `logs/health.md` after every pull: accounts, duplicates, appeared/disappeared, errors, unlinked accounts, watch list. |
| `manual_store.py` | Reads `manual.toml` and `manual_log.csv`; appends log rows. |
| `hub.py` | `summary`: the one read-only view Claude reads to answer questions. |
| `recurring.py` | Recurring runway entries from `[[runway.recurring]]`: schedules, holiday shifts, dated amounts, monthly burn. |
| `spend.py` | The trailing 90-day spend average per checking and card account, minus own transfers, excluded patterns and recurring items. |
| `runway.py`, `runway_cards.py`, `runway_view.py` | The read-only `runway` tool: the day-by-day projection, later card statements as estimates, and the output. |
| `tools.py`, `tools_write.py` | The connector's eleven tools as plain Python (testable without the MCP package); the writes are in `tools_write.py`. |
| `autopay.py` | Watch items for card autopays, built on the fly from each card's cycle and `pay_from`; a hand-written `watch.toml` or `watch_log.csv` item on the same date and account wins. |
| `cycles.py` | Card statement cycles from `[cycles]` in `config.toml`: last/next close, due and pay dates; statement balance = balance minus transactions posted after the close. |
| `transactions.py` | Read-only `transactions` tool: one account, a date range, descriptions re-cleaned, cut to 64 characters and labeled untrusted. |
| `cashflow.py` | Read-only `cashflow` tool: money in and out of checking per week or month. |
| `mcp_server.py`, `mcp_write.py` | The MCP server (part 1b) on `127.0.0.1:8486`; the write tools are declared in `mcp_write.py`. The only files that need a package (`mcp`, pinned; `uv` installs it per script). |
| `remote/` | A copy of `mcp-access-gateway`: the Access JWT proxy on `127.0.0.1:8487`, boot tasks in `\FinanceHub-MCP\`, and a kill switch that leaves the shared tunnel alone. |
| `scan.py` | Personal-data scan. Fixed patterns plus real names and ids read live from the local database, so no real value is stored in the repo. |

## Accounts SimpleFIN can't see

Some accounts are not linked (an HSA at another provider, a savings account, a card). They live in two git-ignored files:

- `manual.toml`: what each account is. **projected** accounts have scheduled flows and optional interest; **snapshot** accounts just hold the last balance you entered.
- `manual_log.csv`: every true-up, snapshot and event, appended by `manual.py`, never edited.

The math, in `manual_model.py`:

- **Projected balance** = newest true-up (the anchor) + scheduled flows after it + one-off events after it + posted interest. Always labeled "estimated".
- **Interest**: daily factor `f = (1 + APY)^(1/365) - 1`. Each day, `accrued += (balance + accrued) * f`; on the posting day the accrued amount is rounded to cents and added. A full month at a constant balance gives `balance * ((1 + APY)^(days/365) - 1)`.
- **Drift** at a true-up = `actual - (projected - deposits that hadn't posted yet)`, so you can see how good each model is.
- **Snapshot** accounts are flagged stale after `stale_days` (default 35).

To true up: read the real balance, then run `python manual.py trueup <account> <date> <amount>`. If scheduled deposits fall within the cutoff (default 5 days) before that date, also say which are already in the balance: `--posted <date>` (repeat for each), `--none-posted` or `--all-posted`. Without one, it stops with an error listing the dates. Deposits not posted stay in the projection.

Every `manual.py` command runs without prompts, so Claude can drive it:

- `--json` prints results as JSON; `--dry-run` previews a true-up, snapshot or event (with the drift) and writes nothing.
- `snapshot <card> <date> <amount> --statement-close D` records an unlinked card's statement for the close on D (one of its close dates, not in the future). It fills the card's `cycle` statement and its autopay watch amount, and never changes its balance.
- `--source claude-chat` records who wrote a row (default `manual`).
- Claude reads balances through `python hub.py summary --json` and writes only through `manual.py` and `watchlist.py`; it never edits the config, toml, csv or raw files directly.

## Watch list writes

`watch.toml` stays the hand-written file. Items added from the chat go to `watch_log.csv` through `watchlist.py` (tools `watch_add`, `watch_dismiss`), append-only: a change is a dismiss plus a new add. The summary's watch list merges `watch.toml`, open `watch_log.csv` adds and card autopays, minus dismissed ids. Ids: `w-<n>` for log items, `t-<8 hex>` for `watch.toml` items, `c-<8 hex>` for an autopay item (that one statement; the next one comes back by itself). An add with the same account, date and amount as an open item is refused with `duplicate_of`; at most 50 log items are open at once. Notes and reasons are cleaned and at most 60 characters.

## Runway

`python runway.py` (tool `runway`) walks checking forward day by day, 90 days by default. It starts from the checking balance minus holds, then adds your recurring entries (`[[runway.recurring]]` in `config.toml`, see `config.example.toml`), card autopays, signed watch items and checking's own 90-day average spend. Card spend builds up on each card and leaves checking on its pay date: the current statement from its cycle, later ones as estimates (charged so far, pending, the card's average and its recurring charges). It reports the low point, days below the checking floor, free cash (balance minus each `[runway.floors]` amount), burn (a month of spending, no income; yearly bills / 12, shared bills at your share) and runway months. It writes nothing. A big one-time payment is kept out of the spend average with a `[[runway.one_off]]` entry (date and amount). Descriptions are only matched against your own patterns, never returned. A watch.toml amount without a sign is listed in `skipped`, since its direction is unknown: write `-12.34` for money out.

## 🔌 Connector (part 1b)

Claude reaches the hub through a narrow MCP connector, not a shell:

```
claude.ai ──► Cloudflare Access (your login only) ──► tunnel ──► remote/access_proxy.py :8487
                                                                     │ re-checks the Access JWT
                                                                     ▼
                                                              mcp_server.py :8486 ──► tools.py
```

| Tool | Does |
|---|---|
| `summary` | Every balance with as-of date and source, plus the watch list. Read-only. |
| `manual_show`, `manual_check` | Estimates and the expect checks. Read-only. |
| `manual_trueup`, `manual_snapshot`, `manual_event` | Writes through `manual.py`. `dry_run` defaults to true; `source` is always `claude-chat`. |
| `watch_add`, `watch_dismiss` | Writes through `watchlist.py` to `watch_log.csv`, by the same rules. |

Only `transactions` returns descriptions, labeled `description_untrusted` (cleaned, 64 characters); no tool returns raw files, and no write tool takes description text. Run it locally with `uv run --script mcp_server.py`; the boot tasks come from `remote/install-tasks.ps1` (elevated PowerShell) once `remote/proxy-config.json` holds the finance Access app's details.

Kill switches, smallest first:

| To stop | Do this | From the phone? |
|---|---|---|
| A leaked grant or token | Cloudflare: the Finance Hub Access app → **Revoke existing tokens** | Yes |
| Finance alone | Cloudflare: remove the shared **Only Omar** policy from the Finance Hub app (re-add it to restore) | Yes |
| Every connector on the shared policy | Cloudflare: set **Only Omar** to Block | Yes |
| The proxy and server on the PC | `remote\remote-switch.ps1 off` (elevated PowerShell) | No |

The tunnel is shared with the MFP connector. This repo's `remote-switch.ps1` never stops it, but the MFP connector's `remote-switch.ps1 off` stops `cloudflared`, so it takes Finance down too.

## Rules the code keeps

- A pull is good for an account only if that account is in the response and no error applies to it. An error naming no account applies to all of them, unless its code is a known notice (`gen.api`).
- Every request covers at most 45 days, SimpleFIN's recommended range.
- Pulls are ordered by `window_end`, then `pulled_at`, then file name. A backfill fetches old windows last, and they must not count as the newest pull.
- A pending row missing from its own account's newest good pull is deleted. Posted rows are never deleted.
- At most 8 requests in any rolling 24 hours, counted from the raw meta files. Tests never call the live API.
- Money is integer cents. Signs are exactly as SimpleFIN sends them: positive means money into the account.

## 🕳️ Known gaps

- No account type from SimpleFIN. Set `kind` and `status` per account in `config.toml`; a dormant account whose value moves on its own (unvested RSUs) can use `dormant_flag = "zero_or_shares"`.
- Matching bank transfers into the savings projection waits until the daily pulls have run for a while; until then transfers are entered as `manual.py event` lines.
- A re-linked institution may get new ids. `report.py` flags a possible duplicate; nothing is merged.
- When the PC is off, the connector can't answer; Cloudflare returns its own error page, not a friendly "hub offline" message.
- Any program running as your Windows user can decrypt the secret file.
- Runway's recurring entries are never checked against posted transactions, so a bill that posts a day or two early is counted again on its scheduled day until that day passes. Approximate watch amounts never match as "seen", so they stay counted until they expire.

## 🛠️ Development

```powershell
python -m unittest -v
```

Plain Python, one job per file, comments explain why. No dependencies without asking first.

The git hooks in `.git/hooks` run `scan.py` before every commit and push. They are not part of the repo, so recreate them on a new clone:

```powershell
Set-Content .git/hooks/pre-commit "#!/bin/sh`npy -3.11 -V >/dev/null 2>&1 && exec py -3.11 scan.py --staged`nexec python scan.py --staged"
Set-Content .git/hooks/pre-push "#!/bin/sh`npy -3.11 -V >/dev/null 2>&1 && exec py -3.11 scan.py --history`nexec python scan.py --history"
```

## License

MIT. See [LICENSE](LICENSE).
