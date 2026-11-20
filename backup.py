"""Weekly backup: copy raw/ and config.toml to the folder named in config.toml.

raw/ is the only copy of history past what SimpleFIN still serves, so it is the
one thing worth backing up. Raw files never change, so a file already in the
backup is skipped. The encrypted secret (secret.dpapi) is deliberately NOT copied:
it only decrypts on this PC, and if it's lost you just make a new Setup Token.
"""
import shutil
import sys
from pathlib import Path

import config


def backup(raw_dir, config_path, dest) -> int:
    """Returns the number of raw files copied."""
    dest = Path(dest)
    (dest / "raw").mkdir(parents=True, exist_ok=True)
    copied = 0
    for f in sorted(Path(raw_dir).glob("*.json")):
        target = dest / "raw" / f.name
        if not target.exists():  # immutable files: never overwrite a backup copy
            shutil.copy2(f, target)
            copied += 1
    if Path(config_path).exists():
        shutil.copy2(config_path, dest / "config.toml")
    return copied


def main() -> int:
    target = config.load()["backup_dir"]
    if not target:
        print("backup_dir is not set in config.toml.")
        return 1
    if Path(target).resolve() == config.ROOT or config.ROOT in Path(target).resolve().parents:
        print("backup_dir must be outside the project folder.")
        return 1
    n = backup(config.RAW_DIR, config.CONFIG_PATH, target)
    print(f"Backup done: {n} new raw files copied.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
