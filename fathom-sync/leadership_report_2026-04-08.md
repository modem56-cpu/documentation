# Fathom Recording Archive — Daily Report
**Date:** April 8, 2026
**Prepared for:** Leadership Team

---

## Executive Summary

The Fathom Recording Archive continues active backfill. As of today the system has
**10,190 meetings** across **83 team members** with **98.3% transcript coverage**,
**72.6% summary coverage**, and **44.0% video coverage**. Five significant issues
were resolved today, including two that had been blocking video downloads and one
that caused a data file corruption event.

---

## Accomplishments — April 8, 2026

### 1. NAS Storage Path Migration — Completed
The Fathom archive on the NAS was relocated from its original folder
(`/mnt/user/Tim/Fathom`) to the new consolidated location under Google Workspace
Archives (`/mnt/user/Google Workspace Archives/Nextcloud/admin/files/Documents/Fathom`).
The server mount was updated and verified — all 83 account folders, the database,
and reports are confirmed accessible at the new path.

### 2. Cheeni (Roccini Rojas) — 60 Videos Downloaded, 195 Remaining
After resolving three separate blockers (see items 3–5 below), video scraping for
Racconi Rojas (`cheeni@yokly.gives`, 553 total meetings) is now active.
60 videos were downloaded today. 195 remain in the queue and will continue on
the next scheduled run.

### 3. Google Login Fix — Hidden Password Field
A bug was discovered and fixed in the Google SSO login sequence. Google injects a
hidden decoy password field (`aria-hidden="true"`) into its login page. The scraper
was waiting for this hidden field to become visible — it never does, causing every
re-authentication attempt to time out after 30 seconds. The fix targets only the
real visible password field. This unblocked all accounts that required a fresh login.

### 4. Account Alias Fix — Auth Using Wrong Email
The scraper was passing the database-stored email (`roccini@yokly.gives`) to Google
login instead of the actual Google account email (`cheeni@yokly.gives`). Google
does not recognise the internal alias, causing auth to fail silently. Fixed so all
authentication operations use the primary account email, while database queries
continue to use all known aliases. Four accounts were affected by this pattern:

| Primary (Google login) | Alias (DB member_email) |
|---|---|
| cheeni@yokly.gives | roccini@yokly.gives |
| markangel@yokly.gives | markangel@agapay.gives |
| miech.rama@yokly.gives | miechelle.baroterama@yokly.gives |
| noreen.turang@yokly.gives | moreen.turang@yokly.gives |

### 5. Accounts File Corruption — Recovered
The root filesystem on the server reached 100% capacity, causing a mid-write
truncation of the `accounts.json` configuration file (all 83 account credentials
and settings). The file was restored from backup. The four aliases above — which
had been added after the backup date — were manually re-added. All accounts are
operational. Immediate mitigation: `sync.log` (135 MB) and a 25 MB CSV file were
moved off the root filesystem, recovering 1.6 GB of space.

### 6. System Workflow Document Created
A comprehensive reference document was written and stored on the NAS at
`/mnt/fathom/docs/SYSTEM_WORKFLOW.md`. It covers the full pipeline architecture,
authentication flow, all known bugs and fixes, account alias mappings, re-auth
procedures, and the current state of every account. This document ensures
continuity across sessions and can be referenced at any time to restore full
operational context.

---

## Overall Archive Coverage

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
| Cheeni / Racconi Rojas | 553 | 358 | 195 | Active today |
| Dale Mesa | 403 | 8 | 395 | Pending |
| Genessa Masanque | 300 | 0 | 300 | Needs auth |
| Jean Reguya | 382 | 116 | 266 | Pending |
| Maria Ailyn Valero | 265 | 0 | 265 | Needs auth |
| Andrea Buenaflor | 299 | 106 | 194 | Pending |

---

## Infrastructure Health

| Component | Status |
|---|---|
| NAS storage | 10 TB free of 42 TB — healthy |
| NAS path | Updated to new location today |
| Database | 31 MB — on NAS — healthy |
| Root filesystem | 99% full — **critical** — log rotation needed |
| Playwright Firefox | Self-healing auto-install — operational |
| Authentication | All 83 accounts — Admin SDK 2SV bypass |
| DB backup | Rolling 30-snapshot — operational |

---

## Next Priorities

1. **Set up log rotation** — root filesystem at 99% is the single biggest risk
   to system stability. `sync.log` must be capped automatically.
2. **Eddie Lee (922 missing videos)** — requires session re-authentication via
   VNC + manual Google SSO. Highest volume gap remaining.
3. **Genessa Masanque (300) and Maria Ailyn Valero (265)** — same re-auth needed.
4. **Continue cheeni backfill** — 195 videos remain in queue, will run automatically.
5. **Update accounts.json.bak** — current backup is from March 26; another
   corruption event would lose any changes made since then.
