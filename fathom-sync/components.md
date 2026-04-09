# Fathom-Sync — Component Reference

**Date:** 2026-03-28

---

## `run.py` — Pipeline Orchestrator

Entry point for the scheduled pipeline. Validates the NAS mount, initialises the DB, then runs phases 1–5 in sequence.

**Key behaviours:**
- Fails fast if NAS is not mounted or not writable (exits before any sync)
- Creates a pre-migration DB backup if schema upgrade is needed
- Records every run in `sync_runs` and `sync_run_accounts`
- Exit code 1 if any account errors occurred; 0 on full success
- Passes `start_date` / `end_date` through to both Phase 2 (SDK sync) and Phase 3 (video download)
- Phase 5 (Gmail audit) runs automatically after Phase 4 unless `--sync-only` or `--scrape-only`

**CLI flags:**

| Flag | Effect |
|---|---|
| `--no-video` | Run Phase 2 SDK sync but skip Phase 3 video download |
| `--to-date YYYY-MM-DD` | Upper date bound for historical fetch or video scope |
| `--sync-only` | Phase 2 only — skips video, backup, and audit |
| `--scrape-only` | Phase 3 only — skips API sync, backup, and audit |
| `--no-backup` | Skip Phase 4 backup (Phase 5 audit still runs) |

**See also:** `docs/runbook.md` for full CLI flag reference.

---

## `sync.py` — Fathom API Sync

Core data ingestion. Two public entry points:

### `sync_account(account, db_path, max_meetings, start_date, end_date)`
Called by `run.py` for Phase 2. Fetches meetings via the Fathom Python SDK and writes them to SQLite + NAS sidecars.

- **Incremental mode** (default): fetches from `last_synced_at - 1h` to `end_date` (or now)
- **Historical mode** (`start_date` set): walks backwards in 90-day windows from `end_date` (or now) to `start_date`
- Rate limit handling: waits 60s on HTTP 429, retries up to 3×
- Meetings returning 403/404 on summary fetch are marked `accessible=0`
- `end_date` parameter added to support `--to-date` scoping from `run.py`

### `ingest_webhook_payload(payload, account_email, db_path, nas_base)`
Called by `webhook_listener.py` for real-time ingestion. Uses the same upsert helpers as the SDK sync path — idempotent.

**Sidecar files written per meeting:**
- `transcript.json` — array of `{speaker, start_seconds, end_seconds, text}` segments
- `summary.json` — `{call_id, summaries: [{type, content}], action_items: [...]}`
- `metadata.json` — title, timestamps, member info, Fathom URL, share URL

---

## `scraper.py` — Video Downloader

Downloads meeting videos via Playwright browser automation. Two modes:

**DB-driven** (default, used by `run.py` Phase 3): queries SQLite for missing videos, grouped by account, one browser context per account.
**CSV-driven** (standalone): reads a Gmail audit CSV, groups by account, opens one browser context per account, downloads all owned videos.

### `scrape_missing_videos(accounts, db_path, start_date, end_date)`
Called by `run.py` Phase 3. Queries SQLite for meetings with `has_video=0`, `accessible=1`, `folder_path IS NOT NULL`, optionally filtered by `start_date` / `end_date`. Groups results by account, opens **one browser context per account** (reuses session across all their missing videos), validates session before starting, and uses `download_video_in_context()` for each video. Generates a scrape report at the end via `scrape_reporter.py`.

### `scrape_from_csv(csv_path, accounts, db_path, nas_base)`
Multi-account CSV-driven downloader. Reads `email` + `fathom_link` columns (compatible with both `fathom_audit_links.csv` and `fathom_links_found.csv`). For each account with links, opens **one browser context** (session reuse) and processes all their links. Resolves web call_id → API call_id via `fathom_url` DB lookup when direct `call_id` match fails. Generates a scrape report at the end.

### `scrape_one(call_id, fathom_url, dest_folder, db_path, session_path, email)`
Downloads a single video (new browser per call). Used by `webhook_listener.py`.

### `download_video_in_context(context, page, call_id, fathom_url, dest_folder)`
Downloads a single video within an already-open Playwright context. Used by both `scrape_from_csv()` and `scrape_missing_videos()`.

### `_hls_fallback(context, fathom_url, part_path)`
Called when the `/download` pre-flight returns HTTP 404. Exports Playwright session cookies to Netscape format and runs `yt-dlp` against `{fathom_url}/video.m3u8`. Returns `True` if yt-dlp downloads a valid file (≥ 5 MB). Used for accounts on Fathom plans that do not expose the `/download` MP4 endpoint.

### `_export_cookies_netscape(context, cookies_path)`
Exports Playwright browser cookies to a Netscape-format cookie file for yt-dlp. Session cookies (`expires: -1`) are set to a far-future timestamp so yt-dlp does not skip them.

**Download flow (all paths):**
1. Pre-flight GET to `{fathom_url}/download`
   - **404** → try HLS fallback (`yt-dlp {fathom_url}/video.m3u8`) — if that also fails, mark `not_owner`
   - **Empty response** → skip (not owner)
2. `page.expect_download()` intercepts the browser file download (2 attempts)
3. **HTTP fallback** — if browser download fails, retries via `requests.get()` with Playwright session cookies
4. Saves to `{call_id}.mp4.part`, verifies size ≥ 5 MB, renames to `{call_id}.mp4`
5. Playwright temp profiles in `/tmp/playwright_firefoxdev_profile-*` are cleaned up after each batch

**Video lands in DB folder automatically:** `scrape_missing_videos()` uses the `folder_path` already in the DB (set during API sync), so videos are placed alongside their transcripts, summaries, and metadata sidecars without any separate merge step.

**Standalone CLI:**
```bash
# CSV-driven — all accounts in accounts.json
python scraper.py --csv fathom_audit_links.csv

# CSV-driven — single account
python scraper.py --csv fathom_links_found.csv --account yzhiel.montero@yokly.gives

# DB-driven (same as run.py Phase 3)
python scraper.py --account yzhiel.montero@yokly.gives
```

---

## `scrape_reporter.py` — Scrape Report Generator

Generates per-run HTML and JSON reports for video download operations.

### `generate_scrape_report(rows, reports_dir=None) -> str`
Accepts a list of dicts with keys: `fathom_link`/`fathom_url`, `email`/`member_email`, `download_status`, `video_path`, `folder_path`. Writes `scrape_report_{timestamp}.html` and a companion `.json` to `reports_dir` (defaults to `FATHOM_REPORTS_DIR` env var or `./reports/`).

**Report contents:**
- Stat blocks: Total, Downloaded, Already on NAS, Not Owner, Failed, Skipped, Inaccessible, Incomplete Sidecars
- Per-video table with status badge, video presence + size, transcript ✓, summary ✓, metadata ✓, NAS folder path
- Yellow row highlight for videos that are on NAS but missing one or more sidecars
- Red ACTION REQUIRED banner when failures or incomplete sidecars are present

**Status colours:**

| Status | Colour |
|---|---|
| `downloaded` | Green |
| `already_downloaded` | Blue |
| `not_owner` | Grey |
| `failed` | Red |
| `skipped` | Light grey |
| `inaccessible` | Amber |

Reports are listed in the admin UI at `/reports` alongside sync reports, with a "Scrape" type badge.

---

## `browser.py` — Playwright Session Helpers

Shared utilities used by `scraper.py`, `api_key_generator.py`, and `webhook_secret_scraper.py`.

| Function | Description |
|---|---|
| `launch_browser(playwright)` | Launches Firefox; reads `FATHOM_HEADLESS` env var |
| `new_context(browser, email, session_state_path, accept_downloads)` | Creates browser context; loads saved session state if file exists |
| `save_session(context, session_state_path)` | Persists cookies/local storage to disk |
| `is_session_valid(page)` | Returns True if page is not showing a login wall |
| `wait_for_dashboard(page, timeout)` | Navigates to Fathom root and checks auth status |
| `virtual_display(width, height)` | Context manager — starts Xvfb on Linux; no-op on Windows or if DISPLAY is set |

---

## `api_key_generator.py` — API Key Creation

Headless browser automation to generate a Fathom API key for a given account.

**Flow:**
1. Load existing session file (skips login if valid)
2. Log into Fathom via Google SSO (`Continue with Google` → fill email/password)
3. Navigate to `/api_clients/new`
4. Fill key name (`fathom-sync-auto-{YYYYMMDD}`), submit form
5. Extract key from success page text
6. Save session for future runs

**2FA:** If detected, waits 120s for operator to complete via VNC. Raises `RuntimeError` on timeout.

---

## `webhook_listener.py` — Webhook Server

HTTP server that receives Fathom real-time meeting-complete events.

**Registration:**
```bash
python webhook_listener.py --register-webhooks --url http://{VM_IP}:8765/webhook
```
Calls Fathom API `create_webhook` per account. Stores `webhook_id` and `webhook_secret` back to `accounts.json`. Idempotent — skips accounts that already have a secret.

**Listener behaviour:**
- Immediately sends HTTP 200 to Fathom (before processing) to avoid Fathom retries
- Verifies HMAC using `Fathom.verify_webhook(account.webhook_secret, headers, body)`
- Rejects payloads from unknown accounts or with invalid signatures
- Calls `sync.ingest_webhook_payload()` then immediately `scraper.scrape_one()`

---

## `db.py` — SQLite Abstraction Layer

All database reads and writes go through `db.py`. Key functions:

| Function | Description |
|---|---|
| `init_db(db_path)` | Creates tables (v2 + `audit_links`), runs migration if v1 detected, adds missing columns |
| `get_conn(db_path)` | Context manager — yields connection with `row_factory`, commits on exit, rolls back on error |
| `upsert_meeting(conn, call_id, data)` | Insert or update a meeting row (COALESCE — existing non-null values preserved) |
| `upsert_attendee(conn, call_id, name, email)` | Deduped by `(call_id, email)` |
| `upsert_action_item(conn, call_id, data)` | Deduped by `(call_id, description)` |
| `get_meetings_missing_video(conn, member_email, start_date, end_date)` | Returns meetings with `has_video=0, accessible=1, folder_path IS NOT NULL`; optionally filtered by ISO date strings, ordered by `started_at DESC` |
| `set_video_path(conn, call_id, video_path)` | Sets `video_path`, `has_video=1`, `video_downloaded_at` |
| `set_meeting_accessible(conn, call_id, False)` | Marks meeting inaccessible (403/404) |
| `start_sync_run / finish_sync_run` | `sync_runs` lifecycle |
| `start_run_account / finish_run_account` | `sync_run_accounts` lifecycle |
| `get_recordings_view(conn, account_email, link_type, search, limit, offset)` | UNION of owned `meetings` + received `audit_links` rows; used by `/recordings` UI |
| `count_recordings(conn, account_email, link_type)` | Returns `{owned, received, total}` counts for the recordings view |
| `get_meetings_for_account(conn, account_email, limit)` | Recent meetings for a given account (used by `/failures` expanded view) |
| `get_last_audit_timestamp(conn)` | `MAX(scan_timestamp)` from `audit_links` (displayed on `/recordings` page) |

---

## `file_structure.py` — NAS Path Generation

Generates and creates the canonical NAS folder hierarchy.

**Key functions:**

| Function | Description |
|---|---|
| `meeting_path(nas_root, member_name, started_at, call_id, title)` | Returns full `Path` for a meeting folder |
| `meeting_folder_name(call_id, started_at, title)` | Leaf name: `YYYY-MM-DD - {call_id} - {sanitized_title}` |
| `sanitize_title(title, max_length)` | Filesystem-safe title (strips `/ \\ : * ? " < > \|`, collapses dashes, max 80 chars) |
| `sidecar_paths(folder)` | Dict of `transcript_json`, `summary_json`, `metadata_json` paths |
| `ensure_folder(path)` | `mkdir -p` — no-op if exists |

---

## `config.py` — Configuration Loader

Loads `accounts.json` and exposes env var accessors.

**`Account` dataclass fields:** `email`, `google_password`, `display_name`, `api_key`, `session_file`, `active`, `needs_reauth`, `webhook_id`, `webhook_secret`

**Key functions:**

| Function | Description |
|---|---|
| `load_accounts()` | Reads `accounts.json`, filters out inactive and email-less entries |
| `save_accounts(accounts)` | Writes full accounts list back to `accounts.json` |
| `get_db_path()` | `FATHOM_DB_PATH` env var |
| `get_nas_mount()` | `FATHOM_NAS_MOUNT` env var |
| `get_lookback_days()` | `DEFAULT_LOOKBACK_DAYS` env var |
| `get_session_dir()` | `FATHOM_SESSION_DIR` env var |

---

## `backup.py` — Database Backup

Copies the SQLite database to `{NAS}/_db_backup/fathom_{YYYY-MM-DD}.db`. Prunes backups older than the 30-backup rolling window.

**Key functions:**

| Function | Description |
|---|---|
| `backup(db_path, backup_dir, max_backups)` | Creates dated backup, prunes excess |
| `create_backup(db_path)` | Alias used by `run.py` pre-migration guard |
| `list_backups(backup_dir)` | Returns sorted list of existing backup paths |

---

## `reporter.py` — Sync Report Generation

Accumulates per-account results and produces three output formats.

**`SyncReporter` usage:**
```python
reporter = SyncReporter(run_id=42)
reporter.start_account("user@example.com", "Jane Smith")
reporter.finish_account("user@example.com", "success", imported=5)
paths = reporter.write_reports()  # writes HTML, Markdown, JSON
```

**Output files** (written to `{NAS}/_reports/` or `./reports/`):
- `sync_report_{timestamp}.html` — styled table with status badges; ACTION REQUIRED banner on failures
- `sync_report_{timestamp}.md` — Markdown summary per account
- `sync_report_{timestamp}.json` — Machine-readable full report

**Status taxonomy:**

| Status | Meaning |
|---|---|
| `SUCCESS` | All meetings imported, no errors |
| `SUCCESS_PARTIAL` | Some errors but continued |
| `FAILED_SESSION_EXPIRED` | Browser session invalid |
| `FAILED_INVALID_API_KEY` | API key rejected by Fathom |
| `FAILED_WRONG_PASSWORD` | Google SSO password incorrect |
| `FAILED_2FA_TIMEOUT` | 2FA prompt not resolved in time |
| `SKIPPED_NO_KEY` | Account has no API key |
| `SKIPPED_NEEDS_REAUTH` | Account flagged for manual reauth |

---

## `matcher.py` — Legacy Video Matcher

One-time utility used during initial migration to match pre-existing video files on the NAS to database meeting records.

**Matching strategy:**
1. **Stage 1 — Exact:** `call_id` / `recording_id` found in filename or parent folder name
2. **Stage 2 — Fuzzy:** `SequenceMatcher` similarity on date + normalized title

**Thresholds:**
- ≥ 0.85 → confirmed match (auto-move)
- 0.60–0.84 → probable match (logged for review, not moved)
- < 0.60 → unmatched → moved to `{NAS}/_unmatched/{MemberName}/`

Not used in the normal pipeline. Run manually if new legacy files need to be reconciled.

---

## `gmail_fathom_auditor.py` — Domain Gmail Audit

Scans yokly.gives domain Gmail accounts for Fathom video links using Google Workspace service account impersonation (domain-wide delegation). Called automatically as Phase 5 of `run.py`; can also run standalone.

**Key behaviours:**
- Authenticates as each domain user via service account DWD — no per-user 2FA required
- Searches Gmail for messages containing `fathom.video/calls/` links, back to `--since` date
- Extracts links from email HTML bodies (catches both sent and received messages per inbox)
- Writes results to both `fathom_audit_links.csv` and the `audit_links` SQLite table (`--db-path`)
- `INSERT OR IGNORE` ensures idempotency — re-runs do not create duplicates
- Resume-capable: progress tracked in `audit_state.json`; use `--resume` to continue

**CLI flags:**

| Flag | Description |
|---|---|
| `--since YYYY-MM-DD` | Scan from this date (default: 2 years ago) |
| `--account EMAIL` | Single account only |
| `--db-path PATH` | SQLite DB to write `audit_links` (default: `FATHOM_DB_PATH` env) |
| `--resume` | Continue from last saved position |
| `--dry-run` | Scan without writing to CSV or DB |

**Usage:**
```bash
# Full domain backfill from 2022 (run once)
python gmail_fathom_auditor.py --since 2022-01-01 --db-path /home/fathom-admin/fathom.db

# Incremental (called automatically by run.py Phase 5)
python gmail_fathom_auditor.py --db-path /home/fathom-admin/fathom.db

# Single account
python gmail_fathom_auditor.py --account user@yokly.gives --since 2024-01-01
```

**Credentials:** Requires `gam-project-gf5mq-97886701cbdd.json` service account key with Gmail API and Admin Directory API scopes.

---

## `fathom_link_requester.py` — Access Request Automation

Playwright browser automation that clicks "Request Access" on restricted Fathom recordings discovered by the Gmail audit.

**Key behaviours:**
- Reads links from `fathom_links_found.csv` (output of `gmail_fathom_auditor.py`)
- Authenticates to Fathom via Google SSO using the requesting user's credentials
- Navigates to each Fathom URL and clicks the access request button if present
- Skips recordings already accessible or already requested
- Logs outcomes per link

**Usage:**
```bash
python fathom_link_requester.py --csv fathom_links_found.csv --account user@yokly.gives
```

---

## `webhook_secret_scraper.py` — Webhook Secret Extraction

Headless browser automation that retrieves webhook secrets from each account's Fathom settings UI.

**Key behaviours:**
- Authenticates to each account via cached session state (falls back to Google SSO)
- Navigates to Settings → Manage to locate the Webhook section
- Extracts `webhook_id` and `webhook_secret`
- Writes both values to `accounts.json` under the matching account entry
- Skips accounts that already have a webhook_secret populated

**Status:** Implemented, not yet run at scale. Pending prioritization.

**See also:** `docs/leadership_report_webhook_secret_collection.md`

---

## Legacy Scripts (Not Part of Main Pipeline)

| File | Description |
|---|---|
| `fathomAuditlog.py` | Early Windows/Selenium script — reconciles downloaded `.mp4` files against a Google Sheets audit log |
| `fathomDownload.py` | Early Windows/Selenium/Chrome script — polls a Google Sheet and downloads Fathom videos listed there |
| `csv_to_accounts.py` | One-time helper to convert a CSV of account info into `accounts.json` format |
| `scripts/run-once/2026-02-25_fathom-api-key-extractor.py` | One-off script to extract existing API keys |

These scripts were predecessors to the current pipeline and are retained for reference only.
