"""Write and list the raw files. raw/ is the permanent record.

Each HTTP response becomes two files:
  2026-12-01T07-17-04.json       the response body, byte for byte
  2026-12-01T07-17-04.meta.json  what we asked for and what status came back
Non-200 responses are saved too, so the daily request cap can count them.
Nothing here ever modifies or deletes an existing file.
"""
import json
import time
from pathlib import Path

KINDS = ("main", "followup", "backfill")


def save(raw_dir, requested_at, window_start, window_end, kind, accounts, status, body: bytes):
    """Store one response. Returns its pull_id (the file name without extension)."""
    assert kind in KINDS
    raw_dir = Path(raw_dir)
    raw_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y-%m-%dT%H-%M-%S", time.localtime(requested_at))
    n = 0
    while True:
        pull_id = stamp if n == 0 else f"{stamp}-{n}"
        try:
            # "xb" = create, fail if it exists: a raw file can never be overwritten.
            with open(raw_dir / f"{pull_id}.json", "xb") as f:
                f.write(body)
            break
        except FileExistsError:
            n += 1
    meta = {"requested_at": int(requested_at), "window_start": int(window_start),
            "window_end": int(window_end), "http_status": int(status),
            "kind": kind, "accounts": list(accounts or [])}
    (raw_dir / f"{pull_id}.meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    return pull_id


def list_pulls(raw_dir):
    """All saved pulls as (pull_id, meta, body_path), in the order the rebuild uses:
    window_end, then requested_at, then name. The last tie-break keeps it deterministic."""
    raw_dir = Path(raw_dir)
    out = []
    for meta_path in raw_dir.glob("*.meta.json"):
        pull_id = meta_path.name[: -len(".meta.json")]
        body = raw_dir / f"{pull_id}.json"
        if body.exists():
            out.append((pull_id, json.loads(meta_path.read_text(encoding="utf-8")), body))
    out.sort(key=lambda p: (p[1]["window_end"], p[1]["requested_at"], p[0]))
    return out


def count_recent(raw_dir, now, seconds=24 * 3600) -> int:
    """Requests made in the last `seconds` (a rolling window, not a calendar day:
    SimpleFIN's limit isn't tied to our time zone). Reads only the small meta files."""
    n = 0
    for meta_path in Path(raw_dir).glob("*.meta.json"):
        if json.loads(meta_path.read_text(encoding="utf-8"))["requested_at"] > now - seconds:
            n += 1
    return n
