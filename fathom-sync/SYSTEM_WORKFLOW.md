# Fathom Sync — System Workflow & Reference Document
**Last updated:** 2026-04-09
**Purpose:** Canonical reference for architecture, flows, known fixes, and operational procedures.
Use this document to restore context after any gap in conversation or session.

---

## 1. System Overview

```
┌─────────────────────────────────────────────────────────────────┐
│                        FATHOM SYNC PLATFORM                      │
│                                                                   │
│  Ubuntu Server (fathom-admin@ubuntu / 192.168.10.24)            │
│  ┌─────────────────┐     ┌──────────────────────────────────┐   │
│  │  Flask Web UI   │     │         run.py (CLI)             │   │
│  │  :5000          │     │  ./setup_and_run.sh [args]       │   │
│  └────────┬────────┘     └───────────────┬──────────────────┘   │
│           │                               │                       │
│           └──────────────┬────────────────┘                      │
│                          ▼                                        │
│              ┌───────────────────────┐                           │
│              │   5-Phase Pipeline    │                           │
│              └───────────────────────┘                           │
│                          │                                        │
│           ┌──────────────┼──────────────┐                        │
│           ▼              ▼              ▼                         │
│    ┌─────────────┐ ┌──────────┐ ┌────────────┐                  │
│    │ Fathom API  │ │Playwright│ │ Gmail/DWD  │                  │
│    │ (metadata)  │ │(Firefox) │ │ (audit)    │                  │
│    └─────────────┘ └──────────┘ └────────────┘                  │
│                          │                                        │
│                          ▼                                        │
│              ┌───────────────────────┐                           │
│              │   SQLite DB           │  ◄── /mnt/fathom/fathom.db│
│              │   /mnt/fathom/        │                           │
│              └───────────────────────┘                           │
└─────────────────────────────────────────────────────────────────┘
                           │
                    SSHFS mount
                    port 51022
                           │
                           ▼
┌─────────────────────────────────────────────────────────────────┐
│  Unraid NAS (root@192.168.10.10)                                 │
│  /mnt/user/Google Workspace Archives/Nextcloud/                  │
│           admin/files/Documents/Fathom/                          │
│  ── mounted at ──► /mnt/fathom/ on Ubuntu server                │
│                                                                   │
│  Contents:                                                        │
│  ├── fathom.db          (31 MB — main database)                  │
│  ├── {MemberFullName}/                                            │
│  │    └── YYYY-MM/                                               │
│  │         └── YYYY-MM-DD - {call_id} - {Title}/                │
│  │              └── video.mp4  (or {call_id}.mp4)               │
│  ├── _db_backup/        (rolling 30-snapshot backups)            │
│  ├── _reports/          (HTML scrape/sync reports)               │
│  ├── _tools/            (shared binaries)                        │
│  └── docs/              (this file)                              │
└─────────────────────────────────────────────────────────────────┘
```

---

## 2. NAS Mount Configuration

**Systemd unit:** `/etc/systemd/system/mnt-fathom.mount`

```
What=root@192.168.10.10:/mnt/user/Google Workspace Archives/
          Nextcloud/admin/files/Documents/Fathom
Where=/mnt/fathom
Type=fuse.sshfs
Options=port=51022, IdentityFile=/home/fathom-admin/.ssh/id_ed25519,
        reconnect, ServerAliveInterval=15, ServerAliveCountMax=3,
        allow_other, default_permissions, uid=1002, gid=1002
```

**To remount after path change:**
```bash
sudo nano /etc/systemd/system/mnt-fathom.mount   # edit What= line
sudo systemctl stop mnt-fathom.automount
sudo systemctl stop mnt-fathom.mount
sudo systemctl daemon-reload
sudo systemctl start mnt-fathom.mount
sudo systemctl start mnt-fathom.automount
```

---

## 3. Pipeline — 5 Phases

```
run.py invoked
     │
     ▼
┌─────────────────────────────────────────────────┐
│ PHASE 1 — API Key Generation  [--generate-keys] │
│                                                  │
│  For accounts missing api_key:                   │
│  Playwright → Fathom Settings → copy API key    │
│  → save to accounts.json                        │
└─────────────────────┬───────────────────────────┘
                      │
                      ▼
┌─────────────────────────────────────────────────┐
│ PHASE 2 — Metadata Sync  [default ON]           │
│                                                  │
│  Fathom API → pull meetings, transcripts,       │
│  summaries → upsert into SQLite meetings table  │
│  Lookback: 90 days (default)                    │
│  Override: --from-date YYYY-MM-DD               │
│            --full (from 2022-01-01)             │
└─────────────────────┬───────────────────────────┘
                      │
                      ▼
┌─────────────────────────────────────────────────┐
│ PHASE 3 — Video Scraping  [--scrape-only]       │
│  (see detailed flow in Section 4)               │
└─────────────────────┬───────────────────────────┘
                      │
                      ▼
┌─────────────────────────────────────────────────┐
│ PHASE 4 — DB Backup  [skip: --no-backup]        │
│                                                  │
│  SQLite → copy to /mnt/fathom/_db_backup/       │
│  Rolling 30 snapshots kept                      │
└─────────────────────┬───────────────────────────┘
                      │
                      ▼
┌─────────────────────────────────────────────────┐
│ PHASE 5 — Gmail Audit  [skip: --sync-only]      │
│                                                  │
│  DWD service account scans all domain inboxes   │
│  for Fathom video links → writes audit_links    │
│  table in SQLite                                │
└─────────────────────────────────────────────────┘
```

**CLI flags quick reference:**
```
python run.py                            # all phases
python run.py --sync-only                # phase 2 only
python run.py --scrape-only              # phase 3 only
python run.py --generate-keys            # phase 1, then all
python run.py --from-date 2021-01-01     # historical from date
python run.py --full                     # from 2022-01-01
python run.py --account user@co.com      # single account
python run.py --no-backup                # skip phase 4
./setup_and_run.sh [args]                # ensures Firefox, then run.py
```

---

## 4. Phase 3 — Video Scrape Flow

```
scrape_missing_videos() called
          │
          ▼
  Query DB: meetings WHERE
  has_video=0 AND accessible=1
  AND folder_path IS NOT NULL
  AND member_email IN account.all_emails()
          │
          ├── 0 results ──► "nothing to download" EXIT
          │
          ▼
  Group rows by member_email
          │
          ▼
  For each account:
  ┌────────────────────────────────────────────┐
  │                                            │
  │  1. _disable_login_challenge(auth_email)   │
  │     └── Admin SDK (brian.monte@) disables  │
  │         Google 2SV for user (10 min window)│
  │                                            │
  │  2. launch_browser()                       │
  │     └── _ensure_firefox()                  │
  │          ├── Firefox binary exists? ──► OK │
  │          └── Missing? ──► playwright       │
  │               install firefox (auto)       │
  │                                            │
  │  3. Load session file (cookies/storage)    │
  │     sessions/{auth_email}.json             │
  │                                            │
  │  4. Navigate to fathom.video/home          │
  │     ├── Session valid? ──────────────────► │
  │     └── Invalid? ──► _login()             ─┤
  │          ├── Google SSO flow               │
  │          ├── Fill email → Next             │
  │          ├── Fill password → Next          │
  │          │   (selector: input[type=        │
  │          │   "password"]:not([aria-        │
  │          │   hidden="true"]))              │
  │          └── Save session on success       │
  │                                            │
  │  5. For each meeting row:                  │
  │     ┌──────────────────────────────────┐  │
  │     │ Try /download endpoint (MP4)     │  │
  │     │  ├── 200 OK ──► download MP4     │  │
  │     │  └── 404    ──► HLS fallback     │  │
  │     │       └── yt-dlp + video.m3u8   │  │
  │     │            └── mux to MP4       │  │
  │     │                                  │  │
  │     │ Verify: filesize >= 98% expected │  │
  │     │ Save to NAS folder path          │  │
  │     │ UPDATE meetings SET has_video=1  │  │
  │     └──────────────────────────────────┘  │
  │                                            │
  └────────────────────────────────────────────┘
```

---

## 5. Authentication Flow (Google SSO)

```
  Super Admin: brian.monte@yokly.gives
  Service Account: gam-project-gf5mq-97886701cbdd.json
  DWD Scopes:
    - admin.directory.user
    - admin.directory.user.security

  Per-account login sequence:
  ┌──────────────────────────────────────────────┐
  │                                              │
  │  Session file exists + valid?                │
  │  ├── YES ──► Skip login entirely             │
  │  └── NO  ──►                                │
  │      Admin SDK: GET user ID for email        │
  │      Admin browser: navigate to              │
  │        admin.google.com/ac/users/{id}/       │
  │        security                              │
  │      Click "Turn off for 10 mins"            │
  │      (removes device push challenge)         │
  │           │                                  │
  │           ▼                                  │
  │      User browser:                           │
  │      fathom.video → Continue with Google     │
  │           │                                  │
  │           ▼                                  │
  │      accounts.google.com                     │
  │      ├── Account chooser? ──► click tile     │
  │      ├── Email field? ──► fill + Next        │
  │      └── Password field?                     │
  │          (NOT aria-hidden) ──► fill + Next   │
  │           │                                  │
  │           ▼                                  │
  │      Redirected to fathom.video/home ──► OK  │
  │      Save session cookies to JSON            │
  │                                              │
  └──────────────────────────────────────────────┘

  CRITICAL: auth_email = account.email (primary)
            NOT member_email (DB alias)
  e.g. use cheeni@yokly.gives NOT roccini@yokly.gives
```

---

## 6. Account → DB Email Mapping (Aliases)

Some accounts have a different email in the Fathom DB (`member_email`)
vs their Google login (`accounts.json` primary email).
The `aliases` field in `accounts.json` bridges this gap.

```
accounts.json email         aliases (member_email in DB)
─────────────────────────── ────────────────────────────
cheeni@yokly.gives          roccini@yokly.gives
markangel@yokly.gives       markangel@agapay.gives
miech.rama@yokly.gives      miechelle.baroterama@yokly.gives
noreen.turang@yokly.gives   moreen.turang@yokly.gives
```

**Rule:** `account.all_emails()` = `[primary] + aliases`
The scraper queries: `WHERE member_email IN account.all_emails()`
Auth operations always use `account.email` (primary), never the alias.

---

## 7. Key Files & Their Roles

```
/home/fathom-admin/fathom-sync/
├── run.py                  Entry point — orchestrates all phases
├── app.py                  Flask web UI (:5000)
├── scraper.py              Phase 3 — Playwright video scraper
├── browser.py              Shared browser utils
│   └── _ensure_firefox()   Auto-installs Firefox if missing (self-healing)
│   └── launch_browser()    Always calls _ensure_firefox() first
├── webhook_secret_scraper.py
│   └── _login()            Google SSO login (shared with scraper)
│   └── _disable_login_challenge()  Admin SDK 2SV disable
├── sync.py                 Phase 2 — Fathom API sync
├── db.py                   SQLite helpers
│   └── get_meetings_missing_video()  Filters: has_video=0, accessible=1,
│                                     folder_path NOT NULL, date range
├── config.py               Load/save accounts.json, env vars
│   └── save_accounts()     Uses ensure_ascii=False (preserves ñ, é etc.)
├── file_structure.py       NAS folder path builder
├── accounts.json           Account list (83 accounts)
├── accounts.json.bak       Last known-good backup (update manually)
├── setup_and_run.sh        Terminal helper — checks Firefox, runs run.py
├── sessions/               Playwright session state JSON files
│   └── {email}.json        Per-account cookies/localStorage
└── docs/ ──symlink──►      /mnt/fathom/docs/

/mnt/fathom/                (NAS mount)
├── fathom.db               MAIN DATABASE (31 MB)
├── _db_backup/             Rolling 30-snapshot DB backups
├── _reports/               HTML scrape/sync reports
├── _tools/                 Shared binaries
└── docs/
    └── SYSTEM_WORKFLOW.md  ◄── THIS FILE
```

---

## 8. Environment Variables

```
Variable                Default                  Purpose
─────────────────────── ──────────────────────── ────────────────────────────
FATHOM_NAS_MOUNT        /mnt/fathom              NAS root path
FATHOM_DB_PATH          /mnt/fathom/fathom.db    SQLite database path
FATHOM_SESSION_DIR      sessions/                Playwright session JSONs
FATHOM_ACCOUNTS_PATH    accounts.json            Account config file
FATHOM_LOG_DIR          /home/fathom-admin/logs  Log output directory
FATHOM_HEADLESS         true                     false = visible browser (VNC)
PLAYWRIGHT_BROWSERS_PATH ~/.cache/ms-playwright  Firefox binary cache
DISPLAY                 (unset)                  :13 for Xvfb virtual display
```

Set in `/etc/environment` (loaded at login, used by systemd service).

---

## 9. Known Issues & Permanent Fixes Applied

### 9.1 Playwright Firefox Auto-Install (Fixed 2026-04-07)
**Problem:** After Playwright pip upgrade, Firefox binary version changes.
Old binary invalid → scrape fails with "Executable doesn't exist".
**Fix:** `browser.py:_ensure_firefox()` called inside `launch_browser()`.
Checks `~/.cache/ms-playwright/firefox-*/firefox/firefox`. If missing,
runs `playwright install firefox` automatically. Self-heals on all triggers.

### 9.2 Google Hidden Password Field (Fixed 2026-04-07)
**Problem:** `input[type="password"]` matches Google's hidden decoy input
(`aria-hidden="true"`, `name="hiddenPassword"`). Playwright waits 30s
for it to become visible — it never does → re-login times out.
**Fix:** `webhook_secret_scraper.py:_login()` uses selector:
`input[type="password"]:not([aria-hidden="true"])`

### 9.3 Alias Email Used for Auth (Fixed 2026-04-08)
**Problem:** Scraper loops by `member_email` (DB alias e.g. `roccini@yokly.gives`)
and passes that to `_login()` and `_disable_login_challenge()`.
Google doesn't know the alias → auth fails.
**Fix:** `scraper.py` sets `auth_email = account.email` (primary) and uses
it for all auth operations. `member_email` is only used for DB queries.

### 9.4 Root Filesystem at 100% (Ongoing)
**Problem:** 8 GB root FS fills up from sync.log (grows to 135 MB+).
Causes SQLite "disk full" errors and truncates files mid-write
(has corrupted `accounts.json` at least once).
**Mitigation:** `sync.log` and `app.log` truncated manually with `truncate -s 0`.
`fathom_audit_links.csv` (25 MB) moved to NAS.
**TODO:** Set up logrotate for `/home/fathom-admin/logs/`.

### 9.5 HLS Fallback for Owned Recordings (Documented 2026-03-25)
**Problem:** Fathom's `/download` endpoint returns 404 for some owned
recordings (Fathom lower-tier plans). Scraper pre-flight incorrectly
marks these as `not_owner`.
**Fix:** Scraper falls back to:
`yt-dlp --cookies {session} https://fathom.video/calls/{id}/video.m3u8`

### 9.6 Accounts.json Backup is March 26 (Risk)
**Problem:** `accounts.json.bak` is from 2026-03-26. Any changes after
that date (aliases, new accounts, webhook secrets) are not in the backup.
**Fix applied 2026-04-08:** Re-added aliases for 4 accounts after restore.
**TODO:** Update `accounts.json.bak` after any significant change.

### 9.7 Phase 3 Firefox Auto-Install Not Running (Active — 2026-04-09)
**Problem:** Despite `browser.py:_ensure_firefox()` being in place, the
firefox-1509 binary is missing and Phase 3 is failing with
`BrowserType.launch: Executable doesn't exist at ...firefox-1509/firefox/firefox`.
`_ensure_firefox()` may not be executing before `sync_playwright()` context is
entered, or the install is silently failing.
**Workaround:** Run `playwright install firefox` manually to restore Phase 3.
**TODO:** Investigate why `_ensure_firefox()` is not catching the missing binary.

### 9.8 Phase 5 Gmail Auditor Timeout (Active — 2026-04-09)
**Problem:** `gmail_fathom_auditor.py` exceeds the 1800-second (30-minute)
hard timeout in `run.py` and is killed before completing.
**Impact:** Phase 5 has not completed in any recent run — audit_links table
is stale.
**Workaround:** Run `--sync-only` or `--no-backup` flags to skip Phase 5 if
a clean metadata sync is needed urgently.
**TODO:** Profile the auditor; likely needs pagination, incremental processing,
or a higher timeout cap.

---

## 10. Re-Authentication Procedure (Stale Session)

When a scrape fails with "Session invalid" and auto re-login also fails
(e.g. Google prompts for manual 2FA, or session is very stale):

```bash
# 1. Connect via VNC to the Ubuntu server desktop
# 2. Run with visible browser:
FATHOM_HEADLESS=false DISPLAY=:13 \
  /home/fathom-admin/venv/bin/python \
  api_key_generator.py --account user@yokly.gives

# 3. Complete Google SSO manually in the browser window
# 4. Session saved automatically to sessions/{email}.json
# 5. Re-run scrape normally
```

---

## 11. Database Schema (Key Columns)

```
meetings table:
  call_id          TEXT  PRIMARY KEY
  account_email    TEXT  (Google login email — matches accounts.json)
  member_email     TEXT  (Fathom-assigned email — may differ, use aliases)
  member_name      TEXT  (Display name — must match NAS folder name)
  title            TEXT
  started_at       TEXT  (ISO 8601)
  duration_seconds INTEGER
  fathom_url       TEXT
  folder_path      TEXT  (NAS path to meeting folder)
  video_path       TEXT  (Full NAS path to video file)
  has_video        INTEGER  0/1
  has_transcript   INTEGER  0/1
  has_summary      INTEGER  0/1
  accessible       INTEGER  1=downloadable, 0=no access
  match_method     TEXT  (how video was matched during migration)
```

---

## 12. Platform Health Snapshot (2026-04-08)

```
Component                    Status
──────────────────────────── ────────────────────────────────────
NAS storage                  10 TB free of 42 TB (77% used)
NAS path (remounted today)   /mnt/user/Google Workspace Archives/
                             Nextcloud/admin/files/Documents/Fathom
SQLite DB                    31 MB — on NAS — healthy
Root filesystem              99% full — CRITICAL — monitor logs
Playwright Firefox           Auto-install active (self-healing)
Authentication               83 accounts — Admin SDK 2SV bypass
DB backup                    Rolling 30-snapshot — operational
accounts.json backup         Restored 2026-04-08 — aliases re-added

Overall archive coverage (10,190 meetings, 83 accounts):
  Videos      4,483 / 10,190   44.0%
  Transcripts 10,016 / 10,190  98.3%
  Summaries    7,402 / 10,190  72.6%
  Fully complete (V+T+S) 3,293  32.3%

Account scrape status (top accounts by meeting count):
  Account                    Total  Videos  Complete  Status
  ─────────────────────────  ─────  ──────  ────────  ──────────────────────
  Calvin Seo                 1,804  1,407     640     PARTIAL — 397 remaining
  Alaine Labrador              937    936     919     COMPLETE (8 scraped today)
  Eddie Lee                    922      0       0     NOT STARTED — needs auth
  Franz Caitlin Salvacion      620    399     332     PARTIAL — 221 remaining
  Majesty Josh Carsido         619    229     213     PARTIAL — 390 remaining
  Cheeni (Roccini Rojas)       553    358     331     IN PROGRESS — 195 remaining
  Dale Mesa                    403      8       8     PARTIAL — 395 remaining
  Jean Reguya                  382    116      83     PARTIAL — 266 remaining
  Genessa Masanque             300      0       0     NOT STARTED — needs auth
  Andrea Buenaflor             299    106     104     PARTIAL — 194 remaining
  Maria Ailyn Valero           265      0       0     NOT STARTED — needs auth
  Csednie Regasa               248    118      73     PARTIAL — 130 remaining
  Mark Angel Quiatchon          91     91      89     COMPLETE
  Aida Manoso                   63     62      44     COMPLETE (1 confirmed missing)
```

---

## 13. Python Environment

```
System Python:  /usr/bin/python3 (3.12.3) — PEP 668 externally managed
                Cannot pip install — use venv

Main venv:      /home/fathom-admin/venv/
                All packages installed here:
                  fathom-python, playwright, flask, requests,
                  pyvirtualdisplay, python-dotenv

Always use:     /home/fathom-admin/venv/bin/python
                (setup_and_run.sh detects this automatically)
```

---

*This document lives at `/mnt/fathom/docs/SYSTEM_WORKFLOW.md`
and is symlinked via `/home/fathom-admin/fathom-sync/docs/`*
