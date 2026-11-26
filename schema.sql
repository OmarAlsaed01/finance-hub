-- hub.sqlite is a cache. rebuild.py deletes and recreates it from raw/*.json,
-- so a schema change is just a rebuild, never a migration.
-- Money is integer cents (never float). Signs are exactly as SimpleFIN sends them.
-- Times are Unix epoch seconds (UTC). "_date" columns are local YYYY-MM-DD text.

CREATE TABLE pulls (                -- one row per raw file (one HTTP response)
    pull_id      TEXT PRIMARY KEY,  -- the raw file name without extension
    pulled_at    INTEGER NOT NULL,  -- when we made the request
    window_start INTEGER NOT NULL,  -- start-date we asked for
    window_end   INTEGER NOT NULL,  -- end-date we asked for
    http_status  INTEGER NOT NULL,  -- 200 means we got a body
    ok           INTEGER NOT NULL,  -- 1 if status 200 and the body parsed as JSON
    kind         TEXT NOT NULL,     -- main, followup or backfill (from the meta file)
    account_filter TEXT NOT NULL    -- comma-separated account ids asked for; '' = all accounts
);

CREATE TABLE pull_errors (          -- one row per errlist entry
    pull_id    TEXT NOT NULL,       -- which pull reported it
    code       TEXT NOT NULL,       -- e.g. con.auth, act.missingdata
    msg        TEXT NOT NULL,       -- cleaned; untrusted text
    conn_id    TEXT NOT NULL,       -- '' if the error names no connection
    account_id TEXT NOT NULL        -- '' if the error names no account
);

CREATE TABLE connections (          -- one row per SimpleFIN connection
    conn_id         TEXT PRIMARY KEY,
    name            TEXT NOT NULL,  -- institution name, cleaned
    org_id          TEXT NOT NULL,
    org_url         TEXT NOT NULL,
    first_seen_pull TEXT NOT NULL,
    last_seen_pull  TEXT NOT NULL
);

CREATE TABLE accounts (             -- one row per account
    account_key     TEXT PRIMARY KEY,  -- 'conn_id/account_id' (ids are only unique per connection)
    conn_id         TEXT NOT NULL,
    account_id      TEXT NOT NULL,     -- SimpleFIN's own id; what an account-filtered request needs
    name            TEXT NOT NULL,     -- cleaned
    currency        TEXT NOT NULL,
    first_seen_pull TEXT NOT NULL,
    last_seen_pull  TEXT NOT NULL,
    last_good_pull  TEXT               -- newest pull (by window_end, pulled_at, name) where this
                                       -- account appeared with no error; NULL if none
);

CREATE TABLE balances (             -- one row per account per pull it appeared in
    account_key   TEXT NOT NULL,
    pull_id       TEXT NOT NULL,
    balance_cents INTEGER NOT NULL,
    available_cents INTEGER,           -- NULL if SimpleFIN did not send it
    balance_date  INTEGER,             -- epoch seconds, NULL if not sent
    good          INTEGER NOT NULL,    -- 1 if no errlist entry applied to this account in this pull
    PRIMARY KEY (account_key, pull_id)
);

CREATE TABLE transactions (         -- one row per transaction
    account_key      TEXT NOT NULL,
    txn_id           TEXT NOT NULL,    -- unique only within the account
    posted_date      TEXT,             -- NULL while pending (posted = 0)
    transacted_date  TEXT,             -- NULL if not sent
    amount_cents     INTEGER NOT NULL, -- positive = money into the account (SimpleFIN's rule)
    description_clean TEXT NOT NULL,   -- cleaned; the raw text is never stored here
    pending          INTEGER NOT NULL, -- 1 if flagged pending or posted = 0
    first_seen_pull  TEXT NOT NULL,
    last_seen_pull   TEXT NOT NULL,
    PRIMARY KEY (account_key, txn_id)
);

CREATE TABLE response_duplicates (  -- the same transaction id more than once in ONE response
    pull_id     TEXT NOT NULL,       -- (the transactions key would otherwise collapse it silently)
    account_key TEXT NOT NULL,
    txn_id      TEXT NOT NULL,
    times       INTEGER NOT NULL     -- how many times it appeared in that response
);

CREATE TABLE holdings (             -- one row per holding per pull, if SimpleFIN sends `holdings`
    pull_id     TEXT NOT NULL,
    account_key TEXT NOT NULL,
    symbol      TEXT NOT NULL,       -- cleaned; '' if not sent
    shares      TEXT NOT NULL        -- exact decimal string, e.g. '12.5'
);

CREATE TABLE meta (                 -- one row of facts about this build
    schema_version INTEGER NOT NULL,
    built_at       INTEGER NOT NULL,  -- differs every build, so --check ignores this table
    raw_file_count INTEGER NOT NULL
);
