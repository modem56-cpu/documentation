"""
Backup utility for fathom-sync.

Copies the SQLite database to /mnt/fathom/_db_backup/fathom_{date}.db
and maintains a rolling window of the most recent 30 backups.

Usage:
    python backup.py              # backup to NAS _db_backup/ folder
    python backup.py --dir PATH   # backup to custom directory
"""

import argparse
import logging
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

DEFAULT_MAX_BACKUPS = 30


def _get_backup_dir(backup_dir: Optional[str] = None) -> str:
    if backup_dir:
        return backup_dir
    nas_mount = os.getenv("FATHOM_NAS_MOUNT", "/mnt/fathom")
    return os.path.join(nas_mount, "_db_backup")


def backup(
    db_path: Optional[str] = None,
    backup_dir: Optional[str] = None,
    max_backups: int = DEFAULT_MAX_BACKUPS,
) -> Path:
    """
    Copy the SQLite database to a date-stamped backup file.

    Filename format: fathom_{YYYY-MM-DD}.db
    Destination: FATHOM_NAS_MOUNT/_db_backup/ (or backup_dir if provided)

    Returns the path to the newly created backup file.
    """
    src_path = db_path or os.getenv("FATHOM_DB_PATH", "/home/fathom/fathom.db")
    src = Path(src_path)
    if not src.exists():
        raise FileNotFoundError(f"Database not found: {src_path}")

    bdir = Path(_get_backup_dir(backup_dir))
    bdir.mkdir(parents=True, exist_ok=True)

    date_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    dest = bdir / f"fathom_{date_str}.db"

    shutil.copy2(src, dest)
    logger.info("DB backed up to %s", dest)
    print(f"Backup created: {dest}")

    _prune_backups(bdir, max_backups)
    return dest


# Keep create_backup() as alias used by run.py's pre-migration guard
def create_backup(
    db_path: str,
    backup_dir: Optional[str] = None,
    max_backups: int = DEFAULT_MAX_BACKUPS,
) -> Path:
    return backup(db_path=db_path, backup_dir=backup_dir, max_backups=max_backups)


def _prune_backups(bdir: Path, max_backups: int) -> None:
    """Remove oldest fathom_*.db backups exceeding max_backups."""
    backups = sorted(bdir.glob("fathom_*.db"))
    excess = len(backups) - max_backups
    if excess <= 0:
        return
    for old in backups[:excess]:
        try:
            old.unlink()
            logger.info("Pruned old backup: %s", old.name)
        except OSError as e:
            logger.warning("Could not remove backup %s: %s", old.name, e)


def list_backups(backup_dir: Optional[str] = None) -> list:
    """Return a sorted list of existing backup file paths (oldest first)."""
    bdir = Path(_get_backup_dir(backup_dir))
    if not bdir.exists():
        return []
    return sorted(bdir.glob("fathom_*.db"))


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s: %(message)s")
    parser = argparse.ArgumentParser(description="Backup fathom SQLite database to NAS")
    parser.add_argument("--dir", metavar="PATH", help="Backup directory (default: NAS _db_backup/)")
    parser.add_argument("--db", metavar="PATH", help="Database path (default: FATHOM_DB_PATH env)")
    args = parser.parse_args()

    from dotenv import load_dotenv
    load_dotenv()

    result = backup(db_path=args.db, backup_dir=args.dir)
    print(f"Done: {result}")


if __name__ == "__main__":
    main()
