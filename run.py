"""
Entry point for the fathom-sync media pipeline.

Phases:
  Phase 1 (keygen)  - Generate API keys for accounts missing them [--generate-keys]
  Phase 2 (sync)    - Pull meeting metadata + transcripts from Fathom API
  Phase 3 (scrape)  - Download videos for meetings without video [skipped by --sync-only]
  Phase 4 (backup)  - Back up SQLite DB to NAS [skipped by --no-backup]

Usage:
  python run.py                            # run all phases
  python run.py --sync-only                # phase 2 only (no video, no backup)
  python run.py --scrape-only              # phase 3 only (no SDK sync)
  python run.py --generate-keys           # generate missing API keys first
  python run.py --full                    # ignore last_synced_at, re-fetch all history
  python run.py --account user@co.com     # one account
  python run.py --no-backup               # skip DB backup
"""

import argparse
import logging
import os
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

from backup import create_backup, backup as backup_db
from config import load_accounts, get_db_path, get_nas_mount, save_accounts
from db import (
    init_db, get_conn, set_last_synced_at,
    start_sync_run, finish_sync_run,
    start_run_account, finish_run_account,
    _needs_migration,
)
from sync import sync_account

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logging.getLogger("httpcore").setLevel(logging.WARNING)
logging.getLogger("httpx").setLevel(logging.WARNING)

logger = logging.getLogger(__name__)


def check_nas_mount(nas_root: str) -> None:
    """
    Verify the NAS is mounted and writable. Exits immediately if not.

    Spec 010: If the NAS is unavailable, run.py exits with a clear error.
    Do not proceed with sync and write partial state without the NAS.
    """
    if not os.path.ismount(nas_root) and not os.path.isdir(nas_root):
        print(f"ERROR: NAS mount not accessible: {nas_root}", file=sys.stderr)
        sys.exit(1)
    probe = os.path.join(nas_root, ".write_probe")
    try:
        with open(probe, "w") as f:
            f.write("ok")
        os.remove(probe)
    except OSError as e:
        print(f"ERROR: NAS mount not writable: {nas_root}: {e}", file=sys.stderr)
        sys.exit(1)


def main():
    parser = argparse.ArgumentParser(description="Fathom media sync pipeline")
    parser.add_argument("--account", metavar="EMAIL", help="Process only this account")
    parser.add_argument("--full", action="store_true",
                        help="Reset last_synced_at and re-fetch full history")
    parser.add_argument("--sync-only", action="store_true",
                        help="Run SDK sync only — skip video scraping and backup")
    parser.add_argument("--scrape-only", action="store_true",
                        help="Run video scraping only — skip SDK sync")
    parser.add_argument("--generate-keys", action="store_true",
                        help="Generate API keys for accounts missing them before sync")
    parser.add_argument("--no-backup", action="store_true",
                        help="Skip DB backup phase")
    parser.add_argument("--limit", type=int, metavar="N",
                        help="Stop after importing N meetings per account (for testing)")
    args = parser.parse_args()

    # -----------------------------------------------------------------------
    # Load config
    # -----------------------------------------------------------------------
    try:
        accounts = load_accounts()
    except FileNotFoundError as e:
        print(f"Error: {e}")
        sys.exit(1)

    if not accounts:
        print("No active accounts found in accounts.json.")
        sys.exit(0)

    if args.account:
        accounts = [a for a in accounts if a.email.lower() == args.account.lower()]
        if not accounts:
            print(f"No active account found with email: {args.account}")
            sys.exit(1)

    db_path = get_db_path()
    nas_root = get_nas_mount()

    # -----------------------------------------------------------------------
    # NAS mount check (fail fast before any file operations)
    # -----------------------------------------------------------------------
    check_nas_mount(nas_root)

    # -----------------------------------------------------------------------
    # Initialise DB (creates tables or runs migration)
    # -----------------------------------------------------------------------
    if os.path.exists(db_path):
        with sqlite3.connect(db_path) as _check_conn:
            if _needs_migration(_check_conn):
                print("Schema migration required — creating backup first...")
                create_backup(db_path)
    init_db(db_path)

    if args.full:
        print("--full flag: resetting last_synced_at for all selected accounts")
        with get_conn(db_path) as conn:
            for account in accounts:
                set_last_synced_at(conn, account.email, None)

    run_start = datetime.now(timezone.utc)

    # -----------------------------------------------------------------------
    # Phase 1: API key generation
    # -----------------------------------------------------------------------
    if args.generate_keys and not args.scrape_only:
        accounts_needing_keys = [a for a in accounts if not a.api_key]
        if accounts_needing_keys:
            print(f"\n[Phase 1] Generating API keys for {len(accounts_needing_keys)} account(s)...")
            from api_key_generator import generate_api_key
            for acct in accounts_needing_keys:
                if acct.needs_reauth:
                    print(f"  Skipping {acct.email} — needs_reauth=True, run headed manually")
                    continue
                print(f"  Generating key for {acct.email}...")
                key = generate_api_key(
                    email=acct.email,
                    google_password=acct.google_password,
                    session_file=acct.session_file,
                )
                if key:
                    acct.api_key = key
                    print(f"  Key generated for {acct.email}")
                else:
                    print(f"  WARNING: Could not generate key for {acct.email}")
            save_accounts(accounts)
        else:
            print("\n[Phase 1] All accounts have API keys — skipping key generation")

    # -----------------------------------------------------------------------
    # Phase 2: SDK sync
    # -----------------------------------------------------------------------
    sync_results = []
    total_imported = 0
    total_errors = 0

    if not args.scrape_only:
        sync_accounts = [a for a in accounts if a.api_key and not a.needs_reauth]
        needs_reauth = [a for a in accounts if a.needs_reauth]

        with get_conn(db_path) as conn:
            run_id = start_sync_run(conn, total_accounts=len(sync_accounts))

        print(f"\n[Phase 2] Syncing {len(sync_accounts)} account(s) (run_id={run_id})")
        if needs_reauth:
            print(f"  Skipping {len(needs_reauth)} account(s) needing reauth: "
                  f"{', '.join(a.email for a in needs_reauth)}")

        for account in sync_accounts:
            with get_conn(db_path) as conn:
                row_id = start_run_account(conn, run_id, account.email)

            try:
                result = sync_account(account, db_path, max_meetings=args.limit)
            except Exception as e:
                logger.error("Account sync failed for %s: %s", account.email, e)
                result = {"account": account.email, "status": "error",
                          "imported": 0, "skipped": 0, "errors": 1,
                          "error_messages": [str(e)]}

            sync_results.append(result)
            status = result.get("status", "error")
            imported = result.get("imported", 0)
            errors = result.get("errors", 0)
            inaccessible = result.get("inaccessible", 0)

            with get_conn(db_path) as conn:
                finish_run_account(
                    conn, row_id, status,
                    meetings_processed=imported,
                    meetings_inaccessible=inaccessible,
                )

        total_imported = sum(r.get("imported", 0) for r in sync_results)
        total_errors = sum(r.get("errors", 0) for r in sync_results)

        with get_conn(db_path) as conn:
            finish_sync_run(conn, run_id,
                            status="success" if total_errors == 0 else "partial",
                            total_meetings=total_imported,
                            total_errors=total_errors)

        print(f"\n[Phase 2 complete] {total_imported} meetings, {total_errors} errors")

    # -----------------------------------------------------------------------
    # Phase 3: Video scraping
    # -----------------------------------------------------------------------
    if not args.sync_only:
        print("\n[Phase 3] Checking for meetings without video...")
        try:
            from scraper import scrape_missing_videos

            dl_results = scrape_missing_videos(accounts, db_path)
            if dl_results["downloaded"] or dl_results["failed"] or dl_results["inaccessible"]:
                print(f"  Downloaded: {dl_results['downloaded']}  "
                      f"Inaccessible: {dl_results['inaccessible']}  "
                      f"Failed: {dl_results['failed']}")
            else:
                print("  All meetings have video — nothing to download")
        except ImportError as e:
            print(f"  Video scraping skipped: {e}")
        except Exception as e:
            logger.error("Video scraping error: %s", e)
            print(f"  Video scraping error: {e}")

    # -----------------------------------------------------------------------
    # Phase 4: DB backup
    # -----------------------------------------------------------------------
    if not args.no_backup and not args.scrape_only:
        print("\n[Phase 4] Backing up database to NAS...")
        try:
            dest = backup_db(db_path=db_path)
            print(f"  Backed up to {dest}")
        except Exception as e:
            logger.error("DB backup failed: %s", e)
            print(f"  WARNING: DB backup failed: {e}")

    # -----------------------------------------------------------------------
    # Final summary
    # -----------------------------------------------------------------------
    run_end = datetime.now(timezone.utc)
    elapsed = run_end - run_start
    elapsed_str = f"{int(elapsed.total_seconds() // 60)}m {int(elapsed.total_seconds() % 60)}s"

    print("\n" + "=" * 60)
    print(f"Fathom Sync Run — {run_start.strftime('%Y-%m-%d %H:%M:%S')} UTC")
    print("=" * 60)
    for r in sync_results:
        status = r.get("status", "unknown")
        imported = r.get("imported", 0)
        errors = r.get("errors", 0)
        print(f"  {r['account']}: {status}, {imported} meetings, {errors} errors")
    if needs_reauth if not args.scrape_only else []:
        print(f"\nAccounts needing reauth ({len(needs_reauth)}):")
        for a in needs_reauth:
            print(f"  {a.email} — run with FATHOM_HEADLESS=false to re-authenticate")
    print(f"\nRun complete in {elapsed_str}")
    print("=" * 60)

    if total_errors > 0 or any(r.get("status") == "error" for r in sync_results):
        sys.exit(1)


if __name__ == "__main__":
    main()
