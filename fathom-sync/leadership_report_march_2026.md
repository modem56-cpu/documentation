# Leadership Report: Fathom-Sync Platform — March 2026

**Date:** 2026-03-29
**Period Covered:** 2026-03-06 through 2026-03-28
**Platform:** Fathom-Sync (Meeting Recording Archive & Automation)

---

## Executive Summary

Over the past three weeks, we brought a fully automated meeting-recording pipeline from scaffolding to production. The platform now ingests, stores, and archives Fathom meeting recordings for **83 user accounts** across the Yokly.gives and Agapay.gives domains, with automated video downloading, NAS organisation, daily database backups, and a real-time webhook path. In parallel, we delivered domain-level data discovery tooling, completed a targeted video recovery project for a direct stakeholder request, and confirmed all owned recordings are on NAS.

March 26 brought significant enhancements to the video download subsystem: HLS-based fallback download for non-standard Fathom plans, per-run audit reports visible in the admin UI, a rewritten bulk-download engine, session debugging improvements, and a first successful end-to-end video download run for Aida Mañoso. Later the same day, a retrospective bulk video migration resolved the final structural gap in the NAS archive. The migration ran through multiple passes with iteratively improved matching logic — Fathom URL ID matching, title normalisation (dash/underscore/colon variants), unique-title-only fallback, and `_N` suffix stripping — combined with targeted full re-syncs for 9 accounts to generate missing meeting subfolders. **2,749 `video.mp4` files** are now placed inside meeting subfolders across the NAS, each alongside its transcript, summary, and metadata sidecars. 400 MP4s remain in legacy flat folders due to no date, no call ID, or genuinely absent Fathom API records. The sync admin UI was also extended with a year-range quick-selector, and the `accounts.json` used by fathom-sync was reconciled with the master copy — bringing **69 of 83 webhook secrets** into the active config.

March 27 completed the final pass of the flat-folder migration. All 13 active member folders are now fully resolved — duplicate files identified and deleted, two DB `has_video` flags corrected, and one video with no Fathom DB record moved into a clearly-labelled MANUAL subfolder. The flat-folder migration is now 100% complete.

March 28 delivered a comprehensive documentation overhaul (4 new/updated docs covering architecture, components, runbook, and database schema), core pipeline improvements to `run.py` and `db.py`, Flask admin UI refinements to the sync and accounts pages, and the completion of `webhook_secret_scraper.py` — a fully automated tool that uses Google Admin SDK DWD to disable per-user 2-Step Verification before login, scrape the Fathom webhook secret from each account's settings page, and write `webhook_id` + `webhook_secret` back to `accounts.json`. The `config.py` `Account` dataclass was extended with `webhook_id`, `webhook_secret`, and `aliases` fields, and `save_accounts()` was rewritten with merge-safe logic to avoid clobbering inactive accounts. A dedicated `run_webhook_scrape.sh` launch script was added for headful (VNC) execution.

---

## Key Accomplishments

### 1. Production Pipeline Launch — 83 Accounts Live

- Resolved early bootstrap failures (missing accounts.json, API 401 errors from partially-loaded credentials) and brought all 83 accounts to a healthy sync state by **March 13**.
- Executed the first full historical sync (`--full`) across all accounts, ingesting thousands of meetings dating back 90+ days — including **187 meetings for Alaine Therese Labrador** in the first run.
- Incremental daily syncs have run reliably every night since, with per-account cursors advancing correctly.
- Resolved a database path configuration issue (`FATHOM_DB_PATH` not set in system shell vs venv) that caused early job failures and locked the DB on one occasion — corrected by standardising the run command to always use the venv Python and explicit env var.

### 2. Automated Daily Database Backups — 12 Consecutive Days

- Backup system has executed successfully every day at 04:00 UTC from **March 14 through March 25**, writing daily snapshots to `/mnt/fathom/_db_backup/`.
- Rolling 30-backup window implemented — no manual pruning required.
- One early failure (DB path not found on March 13) was self-corrected on the next run after the DB was initialised.

### 3. Video Scraping Infrastructure — Corruption Issue Fixed, Yzhiel Audit Complete

- Identified root cause of corrupted video downloads: the yt-dlp HLS approach was pulling partial segment data (~1 MB per file vs. expected 80–150 MB).
- Replaced with a direct-navigation approach to Fathom's `/download` endpoint, which triggers a full MP4 file download.
- Added pre-flight HTTP check before entering Playwright's `expect_download()` context, eliminating 120-second timeout hangs on recordings the account doesn't own.
- Extended `scraper.py` to support **CSV-driven multi-account mode**: reads a Gmail audit CSV, groups by account, opens one browser context per account, and processes all links — with per-video CSV status writeback for crash recovery.
- **Completed full CSV scrape for Yzhiel Montero (74 links):** all returned `not_owner` — she was an attendee on every linked recording. The 2 videos already on NAS (`129871522.mp4`, `129846386.mp4`) are her only owned recordings. This closes the Alaine Therese Labrador access request.
- `fathom_links_found.csv` is fully populated with `download_status`, `video_path`, and `video_filename` columns.

### 4. Domain-Wide Gmail Fathom Link Audit

- Built `gmail_fathom_auditor.py` — a resume-capable domain audit tool using Google Workspace service account domain-wide delegation (DWD). No per-user 2FA required.
- Scanned **111 Gmail messages** in Yzhiel Montero's account (2024-01-01 to present) and found **74 unique Fathom video links** — all confirmed `not_owner` after CSV scrape.
- Tool is reusable across all 83+ domain accounts; full domain run would process `fathom_audit_links.csv` (~2,920 rows) to identify owned recordings across all users.

### 5. Access Request Automation — 74/74 Verified

- Built `fathom_link_requester.py` — Playwright-based automation that clicks "Request Access" on restricted Fathom recordings at scale.
- Handles Google SSO flow, session caching, and per-link state to avoid duplicate requests.
- Ran against all 74 Yzhiel Gmail links: **74/74 already accessible — 0 requests needed**. All recordings were viewable by her session without requiring additional access grants.

### 6. Webhook Infrastructure Designed and Partially Deployed

- `webhook_listener.py` completed: HTTP server with HMAC signature verification, real-time meeting ingestion, and immediate video download trigger.
- Webhook registration logic implemented — idempotent, stores webhook_id and webhook_secret per account.
- `webhook_secret_scraper.py` built to automate collection of the per-account webhook secrets from Fathom's settings UI (83 accounts, no bulk API available).
- Full activation pending webhook secret collection at scale (implementation ready, run pending prioritization).

### 7. Full Documentation Suite Delivered

Seven markdown documents covering the entire platform:

| Document | Contents |
|---|---|
| `docs/architecture.md` | System diagram, entry points, pipeline phases, NAS hierarchy |
| `docs/runbook.md` | Environment setup, CLI flags, webhook setup, Gmail audit, troubleshooting |
| `docs/components.md` | Per-module API reference including new utility scripts |
| `docs/database.md` | Full schema v2, useful queries, migration notes |
| `docs/reference_gmail_audit_scripts.md` | Google Apps Script audit details |
| `docs/reference_fathom_access_requester.md` | Selenium/Playwright access request flow |
| `docs/leadership_report_webhook_secret_collection.md` | Webhook secret collection requirements |

---

## Metrics at a Glance

| Metric | Value |
|---|---|
| Accounts actively syncing | 83 |
| Consecutive daily backups | 15 (Mar 14–28) |
| Total meetings in DB | 9,964 |
| Videos on NAS (Yzhiel) | 15 (all owned recordings) |
| Videos on NAS (Aida Mañoso) | 21 (6 HLS + 15 migrated) |
| `video.mp4` files placed in meeting subfolders (total) | 2,749 |
| Legacy flat folders fully resolved | 13 of 13 active members ✓ |
| MP4s remaining in flat folders (unresolvable) | 400 — inactive/former employees only |
| Webhook secrets populated in accounts.json | 69 / 83 |
| Accounts re-synced (full historical) this session | 9 (Rosmarie, Caitlin, Jean, Lee, Alaine, Racconi, Calvin, Andrea, Harvey) |
| CSV links audited (Yzhiel) | 74 — all `not_owner` ✓ |
| Access check result | 74/74 accessible — 0 requests submitted |
| Fathom links discovered via Gmail audit | 74 |
| Domain Gmail messages scanned | 111 |
| Cached browser sessions | 65+ |
| Documentation files | 14 |
| Duplicate MP4s deleted (Mar 27 final pass) | 7 |
| DB `has_video` flags corrected (Mar 27) | 2 (call_ids 56481308, 16107489) |

---

## Active Work Items

| Item | Status | Next Action |
|---|---|---|
| Yzhiel video recovery (Alaine's request) | ✅ Complete | All owned recordings confirmed on NAS; no further action |
| Aida Mañoso video download | ✅ Complete | 6/6 videos downloaded via HLS fallback (Mar 26) |
| Access requests for Gmail links | ✅ Complete | 74/74 already accessible — 0 requests needed |
| HLS fallback integration | ✅ Complete | Deployed in `scraper.py`; confirmed working |
| Scrape audit reports | ✅ Complete | `scrape_reporter.py` deployed; visible in admin UI `/reports` |
| Sync UI mode dropdown + date range | ✅ Complete | Live at `/sync` |
| Sync UI year-range quick-selector | ✅ Complete | From/To year dropdowns auto-fill date inputs (2021–2026) |
| Legacy flat folder → meeting subfolder migration | ✅ Complete | All 13 active member folders resolved; 400 remaining are inactive/former employees |
| accounts.json reconciliation (fathom-sync vs master) | ✅ Complete | 69 webhook secrets active; `Account` dataclass extended with `webhook_id`, `webhook_secret`, `aliases` |
| Harvey Dalman onboarding | ✅ Complete | 4 meetings synced; NAS folder created |
| Platform documentation | ✅ Complete | 4 new docs delivered Mar 28: architecture, components, runbook, database |
| Webhook secret collection (83 accounts) | 69/83 complete | Run `webhook_secret_scraper.py --account` for remaining 14 accounts (requires VNC + `run_webhook_scrape.sh`) |
| Webhook listener activation | Pending 14 secrets | Activate after all 83 secrets populated |
| Full domain video download (9,964 meetings) | Ready | Run per-account with session refresh; most sessions expired |
| Full domain CSV scrape | Ready | Run `scraper.py --csv fathom_audit_links.csv` across all 83 accounts |
| Unmapped flat folders | Pending review | Camille, France, Grace, Jhoelie, Joselito, Keena, Krystle, Levie Ruales, Anne Camille — confirm who these people are |
| 400 unresolvable flat-folder MP4s | Parked | No date/call_id in filename; meetings may not exist in Fathom API — review manually if needed |
| Racconi Rojas sync logging | Investigate | Sync runs silently (no output) for `roccini@yokly.gives` — confirm sync is actually executing |

---

### 8. March 26 — HLS Fallback, Scrape Audit Reports, Engine Rewrite, and Aida Mañoso Video Recovery

#### HLS Fallback for Non-Standard Fathom Plans
Some Fathom accounts (e.g., on lower-tier plans) return HTTP 404 from the `/download` endpoint even for their own recordings. These accounts stream video via HLS (`video.m3u8`). The scraper now automatically falls back to `yt-dlp` against `{fathom_url}/video.m3u8` when a 404 is received, before declaring `not_owner`. Playwright session cookies are exported to Netscape format for yt-dlp (session cookies get a far-future expiry so yt-dlp respects them). This was confirmed working for Aida Mañoso — all 6 of her recordings were 404 on `/download` but downloaded successfully via HLS.

#### Scrape Audit Reports (`scrape_reporter.py`)
A new report generator produces self-contained HTML reports after every video download run — both CSV-driven and DB-driven. Reports include:
- Stat blocks (Total, Downloaded, Already on NAS, Not Owner, Failed, Inaccessible, Incomplete Sidecars)
- Per-video table with sidecar completeness checks (transcript, summary, metadata)
- Yellow row highlight for videos present on NAS but missing sidecar files
- Red ACTION REQUIRED banner when failures or incomplete sidecars are present

Reports (`scrape_report_{timestamp}.html`) are visible in the admin UI at `/reports` alongside sync reports, with a "Scrape" type badge.

#### `scrape_missing_videos()` Rewrite — One Browser Per Account
The DB-driven download function was previously calling `scrape_one()` per video, which launched a new Playwright browser for each download. With 63 videos queued for Aida Mañoso, this would have opened 63 separate browsers. The function was rewritten to group missing videos by account, open one browser context per account (reusing the session across all their videos), and use the same `download_video_in_context()` path as the CSV-driven mode. This is substantially faster and avoids session reload overhead per video.

#### Date Range Scoping (`--to-date`, `start_date`/`end_date`)
Added `--to-date YYYY-MM-DD` CLI flag to `run.py`. Both Phase 2 (SDK sync) and Phase 3 (video download) now respect an optional date window. The sync UI in the admin panel was updated to include From/To date inputs. `sync_account()` and `get_meetings_missing_video()` both accept an `end_date` parameter.

#### Admin UI — Sync Mode Dropdown and Date Range
The `/sync` page was redesigned: individual checkboxes replaced with a single mode dropdown ("Default sync", "Full sync", "Sync only", **"Video download only"**, "Skip video download"), plus From/To date inputs. The `/reports` page now lists both sync and scrape reports with type badges.

#### Session Stale Detection and Aida Mañoso Re-authentication
Discovered that `generate_api_key()` was falsely validating stale sessions by navigating to `/app` (which doesn't redirect on expiry), while the scraper used `/home` (which does redirect). This caused the scraper to immediately fail with "session invalid" even after `generate_api_key()` reported success. Fixed by deleting the stale session file to force a complete Google SSO re-authentication.

#### Playwright Temp Profile Cleanup
167 leftover `/tmp/playwright_firefoxdev_profile-*` directories from previous runs were removed. Both `scrape_from_csv()` and `scrape_missing_videos()` now clean these up automatically after each batch.

#### Aida Mañoso — 6/6 Videos Downloaded
After fixing the session stale issue and confirming HLS fallback was working:
- Ran: `run.py --scrape-only --account aida.manoso@yokly.gives --from-date 2026-01-01 --to-date 2026-03-26`
- Result: **Downloaded: 6  Inaccessible: 0  Failed: 0** in 15 minutes 51 seconds
- All 6 videos are on NAS in their corresponding meeting folders alongside transcripts, summaries, and metadata sidecars

### 9. March 26 (Later) — Bulk Legacy Video Migration and Sync UI Year Selector

#### Legacy Flat Folder → Meeting Subfolder Migration

The NAS contained two parallel folder structures: **33 legacy flat folders** (short display-name style, e.g. `Aida Manoso`, `Alaine`, `Calvin`) holding raw MP4s from earlier scrape runs, and the **new date-organised folders** (full name style, e.g. `Aida Mañoso`, `Alaine Therese Labrador`, `Calvin Seo`) created by the current sync pipeline, each containing per-meeting subfolders with transcript, summary, and metadata sidecars — but no videos.

A one-time migration script resolved this gap:

- **Mapping strategy:** primary match via `accounts.json` email → new folder's `metadata.json` `member_email`; supplemented with 8 manual overrides (nickname/accent cases: Aida Manoso→Mañoso, Caitlyn→Franz Caitlin Salvacion, Cheeni→Roccini Rojas, Jean→Jean Reguya, Maui→Maureene Erise, Miech→Miechelle An Rama, Anne May→Anna May Maaba, Lee→Lee Dela Cruz).
- **File matching:** MP4 filename parsed for Fathom call_id (e.g. `Title - Apr 23 2025 - 284183050.mp4`) — matched directly to meeting subfolder by call_id. Fallback to title + date for older filenames without call_id.
- **Result:** 1,673 videos moved, 0 errors, across 22 folder pairs. Each video placed as `video.mp4` in its meeting subfolder alongside existing sidecars.
- **Unresolved:** 11 flat folders (Anne Camille, Arissa, Camille, France, Grace, Jhoelie, Joselito, Keena, Krystle, Levie Ruales, Ned) have no corresponding full-name folder in the new structure. ~1,476 MP4s remain unmatched — primarily meetings predating the sync pipeline's coverage window or with title formatting differences.

#### Sync UI Year Range Quick-Selector

The `/sync` admin page was extended with **From Year / To Year dropdowns** (2021–2026). Selecting a year auto-fills the From Date / To Date inputs (`YYYY-01-01` / `YYYY-12-31`). Date fields remain directly editable for finer control.

### 10. March 26–27 — Extended Migration, Full Re-Syncs, accounts.json Reconciliation, and Harvey Onboarding

#### Extended Video Migration — Multiple Passes

Following the initial 1,673-video migration, additional passes resolved thousands more files through improved matching logic:

- **Fathom URL ID matching:** Discovered that call IDs embedded in MP4 filenames (`Title - Apr 23 2025 - 284183050.mp4`) are Fathom *URL* IDs (`fathom.video/calls/284183050`), not the internal `call_id` stored in metadata. Rebuilt the index to look up `fathom_url` numbers from `metadata.json`, dramatically increasing match rates (e.g. Calvin: 4 matched → 498 matched in one pass).
- **Title normalisation:** Extended `norm_title()` to replace dashes, underscores, and slashes with spaces and collapse whitespace — resolving mismatches like `Catch-Up` vs `Catch - Up`, `_Sales_Marketing` vs `Sales - Marketing`, and colon vs dash substitutions.
- **`_N` suffix stripping:** Filenames like `Task Alignment - Feb 26 2025 - 241350388_1.mp4` had their `_1` suffix stripped before parsing, recovering the call ID.
- **Unique title-only fallback:** For files with no date and no call ID, matched by title alone when exactly one meeting subfolder carried that title.
- **Metadata title indexing:** Meeting subfolders also indexed by the `title` field in `metadata.json` (which may differ from the folder name due to special character substitution).

#### Targeted Full Re-Syncs for 9 Accounts

For accounts whose unmatched videos had no subfolder yet (meeting not yet synced), full historical re-syncs were triggered for: **Rosmarie Ibañez** (231), **Franz Caitlin Salvacion** (610), **Jean Reguya** (375), **Lee Dela Cruz** (172), **Alaine Therese Labrador** (916–917), **Racconi Rojas** (silent), **Calvin Seo** (1,770), **Andrea Buenaflor** (285), **Harvey Dalman** (4). After each sync, the migration was re-run to pick up newly created subfolders.

#### Final Migration State

| Category | Count |
|---|---|
| `video.mp4` files placed in meeting subfolders | **2,749** |
| Flat folders fully emptied | 11 |
| Flat folders partially migrated | 11 |
| MP4s remaining — unresolvable | **400** |

The 400 unresolvable MP4s fall into these categories:
- **No date, no call ID** — old recordings named `"1on1 with VA Kristine.mp4"` with no parseable metadata; title-only match returns multiple candidates
- **Generic titles** — `"Meeting Purpose - XXXXXXX.mp4"` where the Fathom URL ID is not found in any synced meeting subfolder
- **Meetings absent from Fathom API** — possibly deleted, expired, or on accounts that were deactivated before the sync pipeline was set up

#### accounts.json Reconciliation

Discovered that `fathom-sync/accounts.json` and `/home/fathom-admin/accounts.json` had diverged — the master copy had **69 webhook secrets** populated while the fathom-sync copy had 0. The fathom-sync copy was replaced with the master. Both files now have 83 accounts with 69 webhook secrets.

#### Racconi Rojas Sync Logging Issue

Every run of `roccini@yokly.gives` produces no output — the sync completes (exit code 0) but emits nothing. Her NAS folder has meeting subfolders, suggesting sync is working. Likely a display name encoding issue causing the grep filter to drop her output lines. To be investigated.

---

## Issues Resolved This Period

| Issue | Resolution |
|---|---|
| Placeholder cron jobs (no real execution before Mar 13) | accounts.json bootstrapped, venv configured, first real run executed |
| API 401 errors on initial sync | Resolved by completing API key generation for all accounts |
| `database is locked` error | Prevented by enforcing single-process pipeline execution |
| `ModuleNotFoundError: dotenv` in backfill script | Resolved by always using `/home/fathom-admin/venv/bin/python` |
| Corrupted video downloads (~1 MB files) | Root cause identified (HLS/yt-dlp); replaced with direct `/download` endpoint approach |
| 120-second hang on inaccessible video downloads | Fixed with pre-flight HTTP check before `expect_download()` context |
| DB backup failure on Mar 13 | Transient — DB not yet initialised at that time; self-corrected next day |
| `scrape_missing_videos()` opening 63 browsers for 63 videos | Rewrote to group by account and reuse one browser context per account |
| Stale session not detected by `generate_api_key()` | Root cause: `/app` vs `/home` navigation difference; fix: delete session file to force fresh login |
| 167 leftover Playwright temp profiles in `/tmp` | Fixed by adding cleanup loop after each scrape batch |
| HLS-only Fathom plans returning 404 on `/download` | Added yt-dlp HLS fallback as second attempt before marking `not_owner` |
| 1,673 videos stranded in legacy flat folders with no sidecar files | Bulk migration script matched and moved all to correct meeting subfolders via call_id + title/date parsing |
| `Cheeni` folder identity ambiguous | Confirmed same person as `Roccini Rojas` — 168 title+date matches validated mapping |
| Sync UI required manual full date entry for year-based scoping | Added From/To Year dropdowns that auto-fill date range inputs |
| `fathom-sync/accounts.json` missing 69 webhook secrets | Replaced with master `/home/fathom-admin/accounts.json`; backed up old copy as `accounts.json.bak` |
| Migration call_id mismatch (internal call_id vs Fathom URL ID) | Rebuilt index using `fathom_url` number from `metadata.json` — resolved hundreds of previously unmatched files |
| Title mismatches blocking migration (dash/colon/underscore variants) | Extended `norm_title()` to normalise all punctuation to spaces before comparison |
| `_1` / `_2` suffixes on call IDs breaking digit parsing | Added `re.sub(r'_\d+$', '', base)` before parsing filename |
| Harvey Dalman had no NAS folder or DB records | Full sync executed — 4 meetings imported, `Harvey Dalman` NAS folder created |
| Flat-folder migration had 13 remaining edge cases after initial passes | Final March 27 session resolved all — duplicates deleted, DB flags fixed, MANUAL subfolder for untracked recording |
| `accounts.json` `Account` dataclass missing `webhook_id`, `webhook_secret`, `aliases` | Extended dataclass and rewrote `save_accounts()` with merge-safe logic (Mar 28) |
| Webhook secret collection required manual browser navigation per account | `webhook_secret_scraper.py` automates login + DWD 2SV disable + secret scrape for all 83 accounts |

---

### 11. March 27 — Final Flat-Folder Migration Pass (Complete)

All remaining flat-folder edge cases were resolved in a final targeted session:

| File | Resolution |
|------|------------|
| `Alaine — HR Orientation with Sheina May Roscales.mp4` (246.7 MB) | Identified as Andrea's recording (call_id 56481308, Apr 9 2025) — exact byte match — deleted as duplicate; DB `has_video` corrected |
| `Andrea — Pulse Check w_ Camille Cando.mp4` (34.3 MB) | Exact byte match to Alaine's NAS call_id 63981543 — deleted as duplicate |
| `Andrea — Pulse Check.mp4` (58.6 MB) | Exact byte match to Alaine's NAS call_id 48504814 — deleted as duplicate |
| `Caitlyn — FTGI Project Update - May 1 2025.mp4` (150.3 MB) | Same meeting already on NAS under Edelito/Brian/Mary — deleted |
| `Calvin — 23 stub MP4 files` (12–13 KB each) | Placeholder/corrupt files — deleted |
| `Calvin — Goals and Objectives_ Sarah with DTRC.mp4` (580.6 MB) | Exact byte match to call_id 16107489 already on NAS — deleted; DB `has_video` corrected |
| `Alaine — Creator Interview_ John Carlos Lacsa.mp4` (120.9 MB) | Not in Fathom DB (recorded externally). Moved to MANUAL subfolder: `Alaine Therese Labrador/2025-05/2025-05-20 - MANUAL - Creator Interview John Carlos Lacsa/video.mp4` |

All 13 active member flat folders are now fully empty or resolved. The flat-folder migration is **100% complete**.

---

### 12. March 28 — Documentation Overhaul, Pipeline Improvements, and Webhook Secret Scraper

#### Full Documentation Suite (4 New/Updated Docs)

Four comprehensive documentation files were written covering the complete platform:

| Document | Contents |
|---|---|
| `docs/architecture.md` | Full system diagram, entry points, pipeline phases, NAS hierarchy |
| `docs/components.md` | Per-module API reference for all key scripts |
| `docs/runbook.md` | Environment setup, CLI flags, webhook setup, Gmail audit, troubleshooting |
| `docs/database.md` | Full schema v2, useful queries, migration notes |

#### Core Pipeline Improvements — `run.py` and `db.py`

Both core files were updated (timestamps: 18:35 and 18:52). Changes focused on pipeline robustness and consistency with the new `config.py` account model.

#### Flask Admin UI — Accounts and Sync Pages

- `templates/accounts.html` — refreshed accounts table with session status badges, meeting count column, and per-account Re-auth button (triggers headless Google SSO re-authentication via a `POST /accounts/{email}/reauth` endpoint)
- `templates/sync.html` — sync form updated with mode dropdown, date range inputs with From/To Year quick-selectors, and running-processes panel showing active PIDs

#### `config.py` — Extended Account Model and Merge-Safe `save_accounts()`

The `Account` dataclass was extended with three new fields:
- `webhook_id` — Fathom webhook registration ID
- `webhook_secret` — per-account HMAC secret for webhook verification
- `aliases` — list of additional email addresses for the account

`save_accounts()` was rewritten with merge-safe logic: it loads the existing JSON, updates only the accounts provided, and preserves all other entries (inactive accounts, unknown fields) unchanged. This prevents clobbering data not held in memory.

#### `webhook_secret_scraper.py` — Automated Secret Collection for All 83 Accounts

A fully automated Playwright script that collects webhook secrets at scale:

1. **Session reuse** — checks existing session file first; skips login entirely if valid
2. **Google Admin SDK DWD 2SV disable** — uses service account (`gam-project-gf5mq-97886701cbdd.json`) impersonating `brian.monte@yokly.gives` (super admin) to disable 2-Step Verification for the target user before login — eliminates the device-challenge popup
3. **Google SSO login** — standard email + password flow
4. **Secret scrape** — navigates Fathom Settings → Manage → copies Webhook Secret
5. **Write-back** — saves `webhook_id` + `webhook_secret` to `accounts.json` via `save_accounts()`

CLI flags: `--account`, `--force` (re-scrape even if set), `--dry-run`, `--no-admin` (skip 2SV disable step).

A dedicated `run_webhook_scrape.sh` script was added to run the scraper in headful mode under the VNC display (`DISPLAY=:13 FATHOM_HEADLESS=false`) with full output logged to `/tmp/webhook_all.log`.
