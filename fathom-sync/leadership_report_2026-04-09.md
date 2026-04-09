# Fathom Recording Archive — Daily Report
**Date:** April 9, 2026
**Prepared for:** Leadership Team

---

## Executive Summary

The Fathom Sync pipeline completed its most recent full run, successfully processing
**75 accounts** and confirming **3,537 meetings** in the database. The database was
backed up to the NAS. Two pipeline phases failed and have been diagnosed: video
scraping (Phase 3) is blocked by a missing Playwright browser installation, and the
Gmail link audit (Phase 5) is timing out at 30 minutes. Both are infrastructure-level
issues with known fixes. One account (`ryan.castro@yokly.gives`) produced a sync error
during Phase 2 and requires investigation.

---

## Accomplishments — April 9, 2026

### 1. Full Account Sync — 75 Accounts Processed
Phase 2 (meeting data sync) completed across all 75 active accounts spanning
yokly.gives, agapay.gives, and agapayfoundation.org. 3,537 meetings were confirmed
in the database, with 70 new meetings imported in the latest time window
(September 2025 onward). 73 accounts completed without errors.

### 2. Database Backup — Successful
Phase 4 completed successfully. A backup of the database was written to the NAS:
`/mnt/fathom/_db_backup/fathom_2026-04-04.db`. The rolling backup archive remains
intact.

### 3. Issues Diagnosed — Phase 3 and Phase 5
Both failing pipeline phases were identified and root-caused:
- **Phase 3 (video scraping):** The Playwright Firefox browser binary is missing
  (version firefox-1509 not installed). Fix: run `playwright install firefox`.
  This is a one-command resolution.
- **Phase 5 (Gmail audit):** `gmail_fathom_auditor.py` hits the 30-minute hard timeout
  before completing. The script needs performance investigation and/or a higher timeout.

---

## Pipeline Status

| Phase | Description | Status |
|---|---|---|
| Phase 1 | Authentication | Operational |
| Phase 2 | Meeting data sync | Operational |
| Phase 3 | Video scraping | **Broken** — Firefox browser not installed |
| Phase 4 | Database backup | Operational |
| Phase 5 | Gmail link audit | **Broken** — script times out at 30 min |

---

## Overall Archive Coverage

*Coverage figures carried from last successful full scan (2026-04-08). No new
video downloads completed today due to Phase 3 failure.*

| Data Type | Archived | Total | Coverage |
|---|---|---|---|
| Transcripts | 10,016 | 10,190 | 98.3% |
| Summaries | 7,402 | 10,190 | 72.6% |
| Videos | 4,483 | 10,190 | 44.0% |
| Fully complete (V+T+S) | 3,293 | 10,190 | 32.3% |

---

## Top Accounts — Video Gap

| Account | Total | Videos | Missing | Status |
|---|---|---|---|---|
| Calvin Seo | 1,804 | 1,407 | 397 | In backfill |
| Eddie Lee | 922 | 0 | 922 | Needs auth |
| Franz Caitlin Salvacion | 620 | 399 | 221 | In backfill |
| Majesty Josh Carsido | 619 | 229 | 390 | In backfill |
| Cheeni / Racconi Rojas | 553 | 358 | 195 | Queued — Phase 3 blocked |
| Dale Mesa | 403 | 8 | 395 | Pending |
| Genessa Masanque | 300 | 0 | 300 | Needs auth |
| Jean Reguya | 382 | 116 | 266 | Pending |
| Maria Ailyn Valero | 265 | 0 | 265 | Needs auth |
| Andrea Buenaflor | 299 | 106 | 194 | Pending |

---

## Infrastructure Health

| Component | Status |
|---|---|
| NAS storage | Healthy |
| Database | On NAS — backed up today |
| Root filesystem | 99% full — **critical** — log rotation still needed |
| Playwright Firefox | **Not installed** — Phase 3 blocked |
| Authentication | All accounts — Admin SDK 2SV bypass |
| DB backup | Rolling snapshots — operational |

---

## Next Priorities

1. **Fix Playwright Firefox** — run `playwright install firefox` to restore video
   scraping (Phase 3). Highest-impact, lowest-effort fix available.
2. **Diagnose Gmail auditor timeout** — Phase 5 has not completed in any recent run;
   needs profiling or a chunked execution strategy.
3. **Investigate ryan.castro@yokly.gives** — Phase 2 error, 0 meetings imported.
4. **Set up log rotation** — root filesystem at 99% remains the single biggest
   infrastructure risk. `sync.log` must be capped automatically.
5. **Eddie Lee (922 missing), Genessa Masanque (300), Maria Ailyn Valero (265)** —
   all require VNC + manual Google SSO re-authentication before video backfill can begin.
6. **Update accounts.json.bak** — current backup is from March 26.
