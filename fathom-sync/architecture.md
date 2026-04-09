# Fathom-Sync — Architecture & System Design

**Last updated:** 2026-04-06
**Version:** 3.1 (post HLS-fallback + NAS DB migration + universal auth)

---

## System Overview

Fathom-Sync is a multi-account archival pipeline that continuously mirrors Fathom.video meeting recordings, transcripts, and AI summaries for all 83 active Yokly team accounts onto a NAS-backed storage system. The system ingests meeting metadata via the Fathom public API, downloads video files through a multi-tier fallback strategy (direct MP4 → Playwright browser download → HLS/m3u8 stream via yt-dlp), stores structured data in a SQLite database on the NAS, and exposes both a Flask web UI and a CLI for operational control. A separate webhook listener captures real-time meeting events from Fathom as they occur.

---

## High-Level Architecture (ASCII)

```
┌──────────────────────────────────────────────────────────────────────────┐
│                         FATHOM-SYNC SYSTEM                               │
│                                                                          │
│  accounts.json  +  .env  +  sessions/*.json                              │
│       │                          │                                       │
│       ▼                          ▼                                       │
│  ┌──────────────────────────────────────────────────────────────────┐   │
│  │                  run.py  (CLI Orchestrator)                       │   │
│  │      Phase 1 ─► Phase 2 ─► Phase 3 ─► Phase 4 ─► Phase 5        │   │
│  └──────────────────────────────────────────────────────────────────┘   │
│         │                 │               │                              │
│    sync.py           scraper.py      backup.py                          │
│   Fathom API       Playwright+yt-dlp  NAS copy                          │
│         │                 │                                              │
│         └────────┬────────┘                                              │
│                  ▼                                                        │
│        /mnt/fathom/fathom.db  (SQLite)                                   │
│        meetings · accounts · sync_state · audit_links                    │
│                  │                                                        │
│                  ▼                                                        │
│        Synology NAS  /mnt/fathom/                                        │
│        ├── {account_email}/                                              │
│        │   └── {call_id}/                                                │
│        │       └── video.mp4                                             │
│        ├── _db_backup/   (rolling 30 snapshots)                          │
│        ├── _reports/     (HTML run reports)                              │
│        ├── _tools/       (ffmpeg + ffprobe BtbN static)                 │
│        ├── docs/         (this documentation)                           │
│        └── fathom.db     (live database — moved to NAS 2026-04-06)     │
│                                                                          │
│  app.py            Flask admin UI      port 5000  HTTP Basic Auth        │
│  webhook_listener  Real-time receiver  port 8765  HMAC-SHA256            │
└──────────────────────────────────────────────────────────────────────────┘
```

---

## 5-Phase Pipeline

The pipeline is orchestrated by `run.py` and divided into five discrete phases. Each phase can be run independently via CLI flags.

| Phase | Name | Description | CLI Flag |
|-------|------|-------------|----------|
| 1 | Key Gen | Generate or rotate Fathom API keys for all accounts via Google SSO browser automation. | `--generate-keys` |
| 2 | Sync Metadata | Call Fathom API for each active account to pull new meeting records (title, date, duration, attendees, transcript, summary). Store raw JSON and parsed fields in SQLite. | `--sync-only` |
| 3 | Download Videos | For each meeting where `has_video=0` and `accessible=1`, attempt video download via the multi-tier decision tree below. Update `has_video`, `video_path`, and `video_downloaded_at`. | `--scrape-only` |
| 4 | Backup DB | Create a timestamped snapshot of `fathom.db` in `/mnt/fathom/_db_backup/`. Retain a rolling window of 30 snapshots. | `--no-backup` to skip |
| 5 | Audit Links | Scan Gmail (via IMAP / Admin SDK) for Fathom share links sent to/from Yokly accounts. Store results in the `audit_links` table. | Runs automatically; skip with `--no-audit` |

### Additional CLI Flags

| Flag | Effect |
|------|--------|
| `--account <email>` | Restrict pipeline to a single account |
| `--generate-keys` | Rotate Fathom API keys for all accounts before syncing |
| `--headless` | Run Playwright browser in headless mode (default: headed) |
| `--dry-run` | Parse and log actions without writing to DB or NAS |
| `--from-date YYYY-MM-DD` | Restrict sync/download to meetings on or after this date |
| `--to-date YYYY-MM-DD` | Restrict sync/download to meetings on or before this date |
| `--full` | Re-fetch all history from 2022-01-01 (ignores `last_synced_at`) |
| `--limit N` | Cap at N meetings per account (for testing) |
| `--no-video` | Phase 2 + Phase 4 only — skip video download |

---

## Video Download Decision Tree

```
Meeting: has_video=0, accessible=1
              │
              ▼
   GET /download (Fathom pre-flight)
              │
       ┌──────┴──────┐
      200            404 / non-MP4
       │                  │
       ▼                  ▼
  Playwright         HTTP direct
  browser DL         GET download
       │                  │
  ┌────┴────┐        ┌────┴────┐
 OK        fail     OK        fail
  │                  │             │
  │                  │             ▼
  │                  │      HLS fallback:
  │                  │      yt-dlp + /video.m3u8
  │                  │      ffmpeg (BtbN static build)
  │                  │      at /mnt/fathom/_tools/
  │                  │             │
  │                  │       ┌─────┴─────┐
  │                  │      OK         empty
  │                  │       │        playlist
  │                  │       │             │
  │                  │       │             ▼
  │                  │       │      accessible=0
  │                  │       │      (skip future
  │                  │       │       retries)
  +──────────────────+       │
              │              │
              ▼              │
         Validate            │
     Content-Length          │
      >= 98% of expected     │
      (HLS: >= 10 KB)        │
              │              │
        ┌─────┴─────┐        │
      PASS         FAIL      │
        │           │        │
        ▼           ▼        │
    DB update:   Delete      │
    has_video=1  partial     │
    video_path   file,       │
    video_       retry       │
    downloaded   next run    │
    _at                      │
        +────────────────────+
```

---

## Auth Sequence

Every account login follows this sequence to ensure cohesive authentication across all 83 accounts:

```
1. Admin SDK: _disable_login_challenge(email)
   └── Uses Google Admin SDK service account (domain-wide delegation)
   └── Disables 2-Step Verification for target account for ~10 minutes
   └── MUST be called BEFORE sync_playwright() opens to avoid nested
       async event loop error ("Playwright Sync API inside asyncio loop")

2. _login(email, password)
   └── Opens Fathom login page via Playwright (Chromium)
   └── Enters credentials
   └── Handles Google OAuth redirect
   └── Saves session cookies to <session_file>

3. Session load on subsequent runs
   └── Loads cookies from <session_file>
   └── Navigates to Fathom dashboard
   └── Verifies session is valid (checks for expected page element)
   └── On success: proceeds to download

4. On failure
   └── Sets needs_reauth=1 in accounts table
   └── Surfaces in web UI for operator action
   └── Re-auth via --generate-keys flag or web Re-auth button
```

---

## Component Map

| File | Role |
|------|------|
| `run.py` | Entry point. Parses CLI flags, orchestrates phase execution, manages logging. |
| `sync.py` | Phase 2. Calls Fathom REST API per account; upserts meeting metadata into SQLite. |
| `scraper.py` | Phase 3. Manages video download pipeline: Playwright sessions, HTTP fallback, HLS fallback via yt-dlp, and Content-Length validation. |
| `backup.py` | Phase 4. Copies `fathom.db` to `/mnt/fathom/_db_backup/` with timestamp. Prunes to 30 snapshots. |
| `app.py` | Flask web application (port 5000). Provides dashboard, per-account views, phase triggers, re-auth controls, and report browsing. |
| `webhook_listener.py` | Flask webhook endpoint (port 8765). Receives real-time Fathom meeting events, validates HMAC signatures, inserts new meeting stubs into SQLite for immediate follow-up sync. |
| `webhook_secret_scraper.py` | Auth helper. Implements `_login()`, `_disable_login_challenge()` (Google Admin SDK), session management utilities, and Fathom webhook secret extraction. |
| `db.py` | SQLite connection management, schema migrations (`v1 → v2`), and all query functions. |
| `reports.py` | Phase 3. Generates per-account and aggregate HTML coverage reports written to `/mnt/fathom/_reports/`. |
| `gmail_fathom_auditor.py` | Phase 5. Scans Gmail inboxes for Fathom share links; writes to `audit_links` table and CSV. |
| `api_key_generator.py` | Phase 1 helper. Browser-automates Fathom API key creation via Google SSO. |
| `accounts.json` | Seed file listing account credentials used to bootstrap and update the `accounts` table. |

---

## NAS Directory Layout

```
/mnt/fathom/
├── fathom.db                          # Primary SQLite database (31 MB, growing)
│                                      # Moved from root FS 2026-04-06
├── _db_backup/                        # Rolling DB snapshots (30 max)
│   └── fathom_2026-04-06T03:00.db
├── _reports/                          # HTML coverage reports (Phase 3)
│   ├── index.html
│   └── <account_email>.html
├── _tools/                            # Static binaries (kept off root FS)
│   ├── ffmpeg                         # BtbN static build (gcc 15.2, N-123837)
│   └── ffprobe                        # Required alongside ffmpeg
├── docs/                              # Operational documentation
│   ├── architecture.md
│   ├── database.md
│   ├── runbook.md
│   └── leadership_report_april_2026.md
└── <account_email>/                   # One directory per account
    └── <call_id>/
        └── video.mp4
```

---

## Infrastructure Table

| Component | Detail |
|-----------|--------|
| Host OS | Linux 6.8.0-41-generic (Ubuntu) |
| Python | 3.10+, virtualenv at `/home/fathom-admin/venv` |
| Browser automation | Playwright (Chromium) |
| HLS downloader | yt-dlp |
| Media processor | ffmpeg + ffprobe — BtbN static build (gcc 15.2, N-123837) at `/mnt/fathom/_tools/` |
| Database | SQLite at `/mnt/fathom/fathom.db` (31 MB) |
| NAS capacity | 44 TB total, 12 TB free, mounted at `/mnt/fathom/` |
| Web UI | Flask, port 5000, HTTP Basic Auth, local network only |
| Webhook listener | Flask, port 8765, HMAC-SHA256 signature validation |
| Auth | Google Admin SDK service account with domain-wide delegation for 2SV bypass |
| Root FS | At 100% capacity — all large artifacts (DB, tools, media) kept on NAS |
| Active accounts | 83 |
| Total meetings tracked | 10,102 (as of 2026-04-06) |

---

## Key Design Decisions

| Decision | Rationale |
|----------|-----------|
| **Database on NAS** (`/mnt/fathom/fathom.db`) | Root filesystem reached 100% capacity in March 2026, causing SQLite I/O errors and risking data loss. NAS provides 12 TB of headroom and is already the canonical storage location for all video files. Moved 2026-04-06. |
| **BtbN ffmpeg static build** | The johnvansickle.com static ffmpeg binary segfaults when processing MPEG-TS streams produced by Fathom's HLS delivery. BtbN build (gcc 15.2, N-123837) handles these streams correctly. Both `ffmpeg` and `ffprobe` must be present at the same path (`/mnt/fathom/_tools/`). |
| **10 KB HLS download threshold** | The 5 MB completion threshold used for direct MP4 downloads is inappropriate for short HLS-delivered recordings, which can legitimately be under 1 MB. 10 KB catches only truly empty or truncated downloads while accepting valid short recordings. |
| **`_disable_login_challenge` before `sync_playwright()`** | `_disable_login_challenge` uses the Google Admin SDK async client. Calling it inside an already-running `sync_playwright()` context triggers a "Playwright Sync API inside asyncio loop" error because Playwright's sync API cannot run inside an existing event loop. Running `_disable_login_challenge` first, before the Playwright context opens, eliminates the nested event loop conflict entirely. |
| **`accessible=0` flag** | Meetings whose HLS playlist is empty have no video on Fathom's servers (Fathom never recorded, the recording was deleted, or the account plan does not include video). Without this flag, the scraper retries these meetings on every run indefinitely, wasting time. Setting `accessible=0` permanently excludes them from the download queue. |
| **Universal auth for all 83 accounts** | Previously only 2 accounts used the Admin SDK 2SV bypass; others relied on stale sessions or manual re-auth. Extending the same cohesive login flow to all accounts eliminates the patchwork of per-account workarounds and makes session management consistent. |
| **Content-Length validation (≥98%)** | Downloads can silently truncate due to network interruptions or Fathom returning a redirect page instead of the video. Comparing the received byte count against the Content-Length header catches partial downloads before they are committed to the DB, ensuring `has_video=1` only when the file is substantially complete. |
