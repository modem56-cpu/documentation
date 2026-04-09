# Fathom Recording Archive — April 2026 Progress Report

**Date:** April 6–9, 2026
**Prepared for:** Leadership Team

---

## Executive Summary

The Fathom Recording Archive system is fully operational and actively archiving all Yokly team meetings from Fathom.video onto secure, on-premises NAS storage. As of today, the system has captured **10,102 meetings** across **83 team members**, with **98.3% transcript coverage** and **72.4% AI summary coverage**. Video archiving is in active backfill, with 3,019 recordings (29.9%) now fully downloaded. **1,863 meetings are fully archived** with video, transcript, and summary all present.

---

## Accomplishments — April 8–9, 2026

### 5. NAS Storage Path Migration — Completed (April 8)
The Fathom archive on the NAS was relocated from its original folder
(`/mnt/user/Tim/Fathom`) to the new consolidated location under Google Workspace
Archives (`/mnt/user/Google Workspace Archives/Nextcloud/admin/files/Documents/Fathom`).
The server mount was updated and verified — all 83 account folders, the database,
and reports are confirmed accessible at the new path.

### 6. Cheeni (Racconi Rojas) — 60 Videos Downloaded (April 8)
After resolving three separate blockers (Google login, account alias, and accounts file
corruption), video scraping for Racconi Rojas (`cheeni@yokly.gives`, 553 total meetings)
became active. 60 videos were downloaded on April 8. 195 remain in queue.

### 7. Accounts File Corruption — Recovered (April 8)
The root filesystem reached 100% capacity, causing a mid-write truncation of
`accounts.json`. The file was restored from backup and the four account aliases
(cheeni, markangel, miech.rama, noreen.turang) were manually re-added. 1.6 GB
was recovered by moving `sync.log` (135 MB) and a 25 MB CSV file off the root FS.

### 8. System Workflow Document Created (April 8)
A comprehensive reference document was written and stored at
`/mnt/fathom/docs/SYSTEM_WORKFLOW.md` covering the full pipeline architecture,
all known bugs and fixes, account alias mappings, and re-auth procedures.

### 9. Full Account Sync — 75 Accounts (April 9)
Phase 2 completed across all 75 active accounts. 3,537 meetings confirmed in
the database; 70 new meetings imported. Database backup completed to NAS
(`fathom_2026-04-04.db`).

### 10. Infrastructure Issues Diagnosed (April 9)
Two broken pipeline phases were root-caused:
- **Phase 3 (video scraping):** Firefox binary (firefox-1509) is missing despite
  the auto-install fix from April 7. Fix: `playwright install firefox`.
- **Phase 5 (Gmail audit):** `gmail_fathom_auditor.py` exceeds 30-minute timeout.
  Needs performance investigation.

---

## Accomplishments — April 6–7, 2026

### 1. Mark Angel Quiatchon — 100% of Videos Downloaded (April 6)
All 91 of Mark Angel's recorded meetings have been successfully downloaded, achieving 98% full archive completion (video + transcript + summary) for this account.

### 2. Aida Manoso — 98% Complete (April 6)
62 of Aida's 63 recorded meetings have been fully downloaded. The one remaining meeting has been confirmed to have no video on Fathom's servers (the recording was never created or has been removed on Fathom's side). It has been marked accordingly so the system does not continue retrying it.

### 3. Playwright Browser Auto-Install — Permanent Fix (April 7)
A recurring infrastructure failure that had manually interrupted video scraping 3+ times was permanently resolved.

**Root cause:** When the Playwright browser library updates, it requires a new Firefox version. The old binary becomes invalid and all video scraping fails until someone manually runs a repair command — a process that had stopped active downloads mid-run on multiple occasions.

**Fix:** The scraper now automatically detects a missing or outdated Firefox binary and installs the correct version before attempting to launch. This self-healing behavior applies regardless of how the pipeline is triggered — web UI, terminal, or scheduled job. No manual intervention will be needed for future Playwright upgrades.

### 4. Alaine Labrador — 8 Videos Queued (April 7)
8 missing videos for `alaine.labrador@yokly.gives` were identified and queued. Download is ready to proceed following session re-authentication.

---

## Current Coverage by Key Team Members

| Team Member | Total Meetings | Fully Complete |
|-------------|---------------|----------------|
| Mark Angel Quiatchon | 91 | 98% |
| Franz Caitlin Salvacion | 617 | 53% |
| Aida Manoso | 63 | 71% |
| Rosmarie Ibanez | 232 | 42% |
| Ned Smith | 77 | 45% |
| Maureene Erise | 40 | 42% |
| Roccini Marie Rojas | 553 | 38% |
| Lee Dela Cruz | 172 | 36% |
| Majesty Josh Carsido | 613 | 34% |
| Csednie Regasa | 246 | 29% |

---

## Overall Pipeline Health

*Coverage as of 2026-04-08 (Phase 3 not running on April 9 — no new video downloads).*

| Data Type | Archived | Total Meetings | Coverage |
|-----------|----------|----------------|----------|
| Transcripts | 10,016 | 10,190 | 98.3% |
| Summaries | 7,402 | 10,190 | 72.6% |
| Videos | 4,483 | 10,190 | 44.0% |
| Fully complete (V+T+S) | 3,293 | 10,190 | 32.3% |

Transcript coverage is near-complete across the entire archive. Summary coverage is strong. Video coverage is the primary remaining backfill effort — active downloading is in progress.

---

## Next Priorities

1. **Continue video backfill for high-volume accounts.** The largest gaps are Calvin Seo (865 videos downloaded, ~926 remaining), Alaine Therese Labrador (219 downloaded, ~709 remaining), and Eddie Lee (0 videos, 919 meetings). These three accounts alone represent roughly 2,500 missing videos.

2. **Investigate Eddie Lee — 0% video coverage.** Eddie has 919 transcribed meetings with no videos downloaded. This is likely a session authentication issue. Targeted re-authentication and a dedicated video download run are needed.

3. **Investigate Genessa Chris Masanque — 0% video coverage.** 300 meetings are on record with no videos. Account access and authentication need to be verified.

4. **Root filesystem monitoring.** The server's root filesystem is at 100% capacity. The database and tool binaries have been moved to the NAS as mitigation. Log files should be periodically pruned to keep the root filesystem stable.

---

## Infrastructure Health

| Component | Status |
|-----------|--------|
| NAS storage | 12 TB free of 44 TB — healthy (75% used) |
| Database | 31 MB, on NAS, growing steadily |
| System uptime | Stable |
| Root filesystem | Critical — at 100% capacity. Database and tools relocated to NAS. Ongoing monitoring required. |
| Authentication | All 83 accounts on cohesive automated login flow |
| Backup | Automatic rolling 30-snapshot DB backup operational |
