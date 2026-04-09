# Fathom-Sync — Operational Runbook

**Last updated:** 2026-04-06

---

## Prerequisites

- Python 3.10+ virtualenv activated: `source /home/fathom-admin/venv/bin/activate`
- Playwright + Firefox installed: `pip install playwright && playwright install firefox`
- `pyvirtualdisplay` + Xvfb (Linux headless): `apt install xvfb && pip install pyvirtualdisplay`
- NAS mounted and writable at `/mnt/fathom` (verify: `ls /mnt/fathom/fathom.db`)
- `accounts.json` populated with all account credentials
- `.env` file present with all required environment variables (see below)
- Google Admin SDK service account key file present (for 2SV bypass)
- ffmpeg + ffprobe at `/mnt/fathom/_tools/` (BtbN static build, gcc 15.2, N-123837)

---

## Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `FATHOM_DB_PATH` | `/mnt/fathom/fathom.db` | SQLite database path (on NAS since 2026-04-06) |
| `FATHOM_NAS_MOUNT` | `/mnt/fathom` | NAS root mount point |
| `FATHOM_SESSION_DIR` | `./sessions` | Directory containing Playwright session state JSON files |
| `FATHOM_ACCOUNTS_PATH` | `./accounts.json` | Account credentials file |
| `FATHOM_LOG_DIR` | `./logs` | Log file output directory |
| `FATHOM_HEADLESS` | `true` | Run browser headless (`false` for VNC debug sessions) |
| `DEFAULT_LOOKBACK_DAYS` | `90` | Days to look back on first sync for a new account |
| `FATHOM_DOWNLOAD_TIMEOUT` | `3600` | Video download timeout in seconds |
| `WEBHOOK_PORT` | `8765` | Webhook listener port |
| `ADMIN_USER` | `admin` | Flask admin UI username (HTTP Basic Auth) |
| `ADMIN_PASSWORD` | _(none)_ | Flask admin UI password (open if unset — dev mode only) |
| `ADMIN_PORT` | `5000` | Flask admin UI port |
| `FATHOM_REPORTS_DIR` | `/mnt/fathom/_reports` | HTML report output directory |
| `FLASK_SECRET_KEY` | _(random)_ | Flask session signing key |

---

## Running the Pipeline (CLI)

All commands should be run from `/home/fathom-admin/fathom-sync/` with the venv activated.

### Full run (all phases)
```bash
python run.py
```

### Common phase-specific commands

| Command | Effect |
|---------|--------|
| `python run.py --generate-keys` | Generate/rotate API keys (Phase 1), then run all subsequent phases |
| `python run.py --sync-only` | Phase 2 metadata sync only — no video download, no backup |
| `python run.py --no-video` | Phase 2 sync + Phase 4 backup, skip Phase 3 video download |
| `python run.py --scrape-only` | Phase 3 video download only — no API sync |
| `python run.py --no-backup` | All phases except Phase 4 DB backup |
| `python run.py --full` | Re-fetch all history from 2022-01-01 (ignores `last_synced_at`) |
| `python run.py --from-date 2026-01-01` | Sync/download from a specific date forward |
| `python run.py --to-date 2026-03-31` | Scope sync/download up to and including this date |
| `python run.py --account user@yokly.gives` | Single account only |
| `python run.py --limit 10` | Cap at 10 meetings per account (for testing) |

### Date range examples
```bash
# Download videos from Q1 2026 only
python run.py --scrape-only --from-date 2026-01-01 --to-date 2026-03-31

# Sync meeting metadata for a specific account since February
python run.py --sync-only --account user@yokly.gives --from-date 2026-02-01
```

`run.py` verifies the NAS is mounted and writable before doing anything. It exits immediately with an error if the NAS is unavailable.

---

## Running via Web UI

```bash
python app.py
# Open http://localhost:5000 in a browser
```

### Web UI Routes

| Route | Description |
|-------|-------------|
| `/` | Dashboard — recent sync runs, total meetings, account count |
| `/accounts` | List all accounts with meeting counts and status |
| `/accounts/new` | Add a new account |
| `/accounts/<email>/edit` | Edit account credentials or trigger re-auth |
| `/sync` | Trigger a sync run with mode dropdown and optional date range; view live output |
| `/reports` | Browse HTML sync and scrape reports (newest first, up to 50) |
| `/failures` | Failed sync run accounts with expandable per-account meeting lists |
| `/recordings` | Full recordings audit — all owned and received Fathom links; filterable by account, type, and search |
| `/recordings/<id>/transcript` | View transcript segments for a specific meeting |
| `/recordings/<id>/summary` | View AI summary text for a specific meeting |
| `/recordings/<id>/video` | Stream the local NAS video file (MP4) |

### Sync UI mode options

| Mode | Equivalent CLI flag |
|------|---------------------|
| Default sync (incremental) | _(none — default behaviour)_ |
| Full sync (ignore last_synced_at) | `--full` |
| Sync only — skip video download | `--sync-only` |
| Video download only | `--scrape-only` |
| Skip video download | `--no-video` |

The Sync UI also accepts **From** / **To** date inputs (`YYYY-MM-DD`) to scope the operation.

Protected by HTTP Basic Auth (`ADMIN_USER` / `ADMIN_PASSWORD`). If `ADMIN_PASSWORD` is not set, access is open (dev mode only).

---

## How to Add a New Account

1. Add a row to `accounts.json` with the account's email, display name, and Google password.
2. Run key generation for the new account:
   ```bash
   python api_key_generator.py --account newuser@yokly.gives
   ```
3. Complete Google SSO in the browser (or via VNC if headless).
4. Confirm `api_key` is populated in `accounts.json`.
5. Import into the DB:
   ```bash
   python run.py --sync-only --account newuser@yokly.gives --full
   ```
6. Copy the master accounts file if needed:
   ```bash
   cp /home/fathom-admin/accounts.json /home/fathom-admin/fathom-sync/accounts.json
   ```

---

## How to Re-Authenticate a Session

When an account's session expires or authentication fails, `needs_reauth` is set to `1` in the DB and the account is skipped in pipeline runs.

1. In `accounts.json`, verify `needs_reauth` is set to `true` for the affected account.
2. Set `FATHOM_HEADLESS=false` in `.env` (to allow manual interaction via VNC).
3. Run the key generator for that account:
   ```bash
   python api_key_generator.py --account user@yokly.gives
   ```
4. Complete Google SSO / 2FA in the browser window.
5. Once session is saved, clear the flag:
   ```bash
   # In the DB directly:
   sqlite3 /mnt/fathom/fathom.db "UPDATE accounts SET needs_reauth=0 WHERE email='user@yokly.gives';"
   ```
   Or use the web Re-auth button at `/accounts/<email>/edit`.
6. Re-enable headless mode and resume normal pipeline runs.

Alternatively, use the `--generate-keys` flag to attempt automated re-auth for all flagged accounts:
```bash
python run.py --generate-keys --account user@yokly.gives
```

---

## Troubleshooting

| Symptom | Likely Cause | Resolution |
|---------|--------------|------------|
| `disk I/O error` on DB operations | Root filesystem at 100% capacity | Run `df -h /` to confirm. Clear `/tmp`, truncate large log files, or ensure `FATHOM_DB_PATH` points to NAS (`/mnt/fathom/fathom.db`). |
| `Playwright Sync API inside asyncio loop` | `_disable_login_challenge` called inside `sync_playwright()` context | Ensure `_disable_login_challenge(email)` is called before `sync_playwright()` opens — not inside it. This is the correct order in `webhook_secret_scraper.py`. |
| `ffmpeg exited with code 234` | HLS playlist is empty — no video exists on Fathom's servers | Mark the meeting inaccessible: `UPDATE meetings SET accessible=0 WHERE call_id='<id>';` This prevents future retry loops. |
| `ffprobe not found` or ffmpeg segfault | Using wrong ffmpeg binary (johnvansickle build segfaults on MPEG-TS) | Use `--ffmpeg-location /mnt/fathom/_tools/` flag. Ensure both `ffmpeg` and `ffprobe` are present at `/mnt/fathom/_tools/`. |
| `Downloaded file too small` / video rejected | HLS video file legitimately small; 5 MB threshold is too high for short recordings | The correct threshold for HLS downloads is 10 KB. Confirm `scraper.py` applies the 10 KB threshold for m3u8 downloads and 98% Content-Length check for direct MP4. |
| Session auth failure / `needs_reauth` set | Session expired, wrong password, or 2FA challenge not bypassed | Run `--generate-keys` flag or use web Re-auth button. Ensure `_disable_login_challenge` is called before login. |
| `NAS mount not accessible` | NAS not mounted | Run `mount /mnt/fathom` or check NAS connectivity. Pipeline exits immediately if NAS is unavailable. |
| `database is locked` | Another pipeline process holds a write lock | Wait for the other process to finish. Avoid running parallel pipeline instances against the same DB. |
| `ModuleNotFoundError` | Running outside the venv | Use `/home/fathom-admin/venv/bin/python run.py` instead of system Python. |
| Video 404 pre-flight, HLS also fails | Fathom plan does not expose download endpoint and no HLS stream exists | Meeting will be marked `accessible=0` automatically after HLS failure. |
| Stale session — scraper fails despite valid session | Session state saved by `api_key_generator.py` uses `/app` endpoint; scraper uses `/home`. They behave differently on session expiry. | Delete stale session: `rm sessions/user@yokly.gives.json`, then re-run `api_key_generator.py --account user@yokly.gives` to force fresh login. |

---

## Monitoring

**Log files:** Written to `$FATHOM_LOG_DIR` (default `./logs/`). One log file per pipeline run, timestamped. Truncate periodically to keep root FS clear:
```bash
find /home/fathom-admin/fathom-sync/logs/ -name "*.log" -mtime +30 -delete
```

**HTML reports:** Generated at `/mnt/fathom/_reports/` during Phase 3. Browse via the web UI at `/reports`, or directly on the NAS. Reports show per-account meeting counts, video coverage, and download errors.

**DB stats (quick check):**
```bash
sqlite3 /mnt/fathom/fathom.db "
SELECT COUNT(*) as total,
       SUM(has_video) as videos,
       SUM(has_transcript) as transcripts,
       SUM(has_summary) as summaries
FROM meetings;"
```

---

## Database Backup

Backups run automatically as Phase 4 of every pipeline execution. Configuration:

- Location: `/mnt/fathom/_db_backup/`
- Naming: `fathom_YYYY-MM-DD.db`
- Retention: Rolling 30 snapshots (oldest pruned automatically)

Manual backup:
```bash
python backup.py
python backup.py --db /mnt/fathom/fathom.db --dir /mnt/fathom/_db_backup/
```

---

## Root Filesystem Space Management

The root filesystem (`/`) is at 100% capacity. Key mitigations already in place:

- **Database on NAS:** `FATHOM_DB_PATH=/mnt/fathom/fathom.db` — confirmed in `.env`
- **Tools on NAS:** ffmpeg and ffprobe at `/mnt/fathom/_tools/` (not on root FS)
- **Video files on NAS:** All MP4s written to `/mnt/fathom/<account>/`

Ongoing maintenance:
```bash
# Check root FS usage
df -h /

# Truncate old logs
find /home/fathom-admin/fathom-sync/logs/ -name "*.log" -mtime +14 -delete

# Clear Playwright temp profiles left by crashed runs
rm -rf /tmp/playwright_*

# Clear pip cache if needed
pip cache purge
```

Do not move any pipeline DB writes back to root FS. Monitor with `df -h /` before long pipeline runs.
