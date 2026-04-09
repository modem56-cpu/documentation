# Reference: Gmail Fathom Link Audit Scripts (Google Apps Script)

**Date:** 2026-03-25
**Type:** Google Apps Script (JavaScript)
**Purpose:** Scan all yokly.gives domain Gmail accounts for Fathom video links and log them to Google Sheets

---

## Overview

Two scripts running in Google Apps Script (bound to a Google Spreadsheet):

1. **Full Domain Audit** — scans every user in `yokly.gives` via Gmail API + Admin Directory API
2. **Single-User Audit** — scans one specific user (`yzhiel.montero@yokly.gives`) from a fixed start date

Both scripts log discovered Fathom links to an `AuditLogs` sheet and write progress to an `AuditStatus` sheet.

---

## Configuration Constants

```js
const DOMAIN               = "yokly.gives";
const SHEET_LOGS           = "AuditLogs";
const SHEET_STATUS         = "AuditStatus";
const MAX_THREADS_PER_USER = 50;
const MAX_EXECUTION_MS     = 5.5 * 60 * 1000;   // 5.5 minutes (Apps Script limit)

const FATHOM_LINK_PATTERN = /(?:https:\/\/fathom\.video\/calls\/|https%3A%2F%2Ffathom\.video%2Fcalls%2F)([0-9A-Za-z_-]+)/g;
```

---

## Script Properties (Resumability)

| Property | Purpose |
|---|---|
| `LAST_SCAN_DATE` | ISO timestamp of the last completed scan window start |
| `LAST_SCAN_ID` | Last processed message ID (e.g. `msg abc123`) |
| `LAST_SCAN_EMAIL` | Email address of the last processed user |
| `RESUME` | `'true'` when a timed-out run needs to be continued |
| `OFFSET` | User list index to resume from |
| `ORIGINAL_SINCE` | The original `sinceDate` for the whole audit run (preserved across resumes) |

---

## Sheet Structure

### `AuditLogs`
| Column | Description |
|---|---|
| Email | Domain user whose mailbox contained the link |
| FathomLink | Full Fathom URL (`https://fathom.video/calls/{id}`) |
| Event | Source type (`Email`) |
| Sent Date | Date of the email |
| Scan Timestamp | When the link was logged |
| Sender | Email `From` header |
| Recipients | Combined `To`, `Cc`, `Bcc` headers |
| Details / MsgID | Gmail message ID |

### `AuditStatus`
Tracks run state: completion status, start time, last scan ID/email, last month processed, match count, errors.

---

## Full Domain Audit

### Entry Point: `runFullAudit()`

1. Checks `RESUME_PROP` — if resuming, reads `ORIGINAL_SINCE` and `LAST_SCAN_EMAIL` to pick up where it left off
2. Calls `getAllDomainUsers(DOMAIN)` via Admin Directory API
3. For each user, calls `scanUserMailbox(user, sinceDate, resumeFromMsgId, startTime)`
4. On timeout: sets `RESUME_PROP='true'`, records last position, creates a 1-minute time-based trigger → `resumeFullAudit()`
5. On completion: calls `printRecommendations()`, writes status summary, sends completion email

### `scanUserMailbox(user, sinceDate, resumeFromMsgId, startTime)`

- Queries Gmail API: `fathom after:{YYYY/MM/DD}` (or just `fathom` on resume, to guarantee finding the resume message ID)
- Paginates all pages via `searchUserMessagesAllPages()`
- Extracts HTML body from each message, matches against `FATHOM_LINK_PATTERN`
- Appends each match to `AuditLogs` sheet
- Returns `false` if timeout hit (caller schedules resume trigger)

### `scanAgapayEmailsForFathomLinks(errors, sinceDate, offset, startTime, lastScanId, lastScanEmail, isResume)`

Alternative scan loop that iterates users by index (`offset`). Handles resume by skipping messages until `lastScanId` is matched, then processing from there.

### `scanAgapayEmailsForFathomLinksForResumeUser(...)`

Dedicated resume scan for the last partially-processed user. Uses query `fathom` (no date filter) to guarantee the resume message ID is found.

---

## Single-User Audit

```js
var TARGET_EMAIL    = "yzhiel.montero@yokly.gives";
var SHEET_NAME      = "yzhiel.montero";
var SCAN_START_DATE = new Date('2024-01-01T00:00:00');
```

### Entry Point: `runSingleUserAudit()`

1. Initialises dedicated sheets (`yzhiel.montero`, `yzhiel.montero-status`)
2. Calls `scanUserMailbox(TARGET_EMAIL, SCAN_START_DATE)`
3. Writes status summary, stores last scan date, sends completion email

Uses the same shared helpers (`getAccessTokenForUser`, `searchUserMessagesAllPages`, `getMessageBody`, `extractHtmlBodyFromPayload`) from the main script.

---

## Deduplication: `removeDuplicateFathomLinks()`

Removes duplicate `FathomLink` values from the `yzhiel.montero` sheet.

- Reads all rows, filters by unique `FathomLink` value (first occurrence kept)
- Clears sheet and rewrites deduplicated rows

---

## Authentication: `getAccessTokenForUser(userEmail)`

Uses a **service account with Domain-Wide Delegation (DWD)** to impersonate domain users.

- **Service account:** `gmailscannerbot@top-reef-460217-n8.iam.gserviceaccount.com`
- **Scopes granted:**
  - `gmail.readonly`
  - `admin.directory.user.readonly`
  - `drive.readonly`
- Builds a signed JWT (RS256), exchanges it for an OAuth2 access token via `https://oauth2.googleapis.com/token`
- Token is valid for 1 hour per call

> **Security note:** The private key is currently embedded as a string literal in the script. It should be moved to Script Properties or Secret Manager before any further distribution.

---

## Helper Functions

| Function | Description |
|---|---|
| `getAllDomainUsers(domain)` | Paginates Admin Directory API to return all users in the domain |
| `searchUserMessagesAllPages(token, email, query)` | Paginates Gmail `messages.list` (500 per page) until all results fetched |
| `getMessageBody(token, email, messageId)` | Fetches full message object from Gmail API |
| `extractHtmlBodyFromPayload(payload)` | Recursively walks MIME parts to find and decode `text/html` body |
| `extractBodyFromPayload(payload)` | Alternative body extractor (handles both single-part and multipart) |
| `initializeAuditSheets()` | Creates/clears `AuditLogs` and `AuditStatus` sheets with headers |
| `writeStatusSummary(startTime, matches, errors)` | Writes run summary to `AuditStatus` |
| `printRecommendations()` | Logs best-practice recommendations to Apps Script execution log |
| `setLastScanDate(d)` | Persists last scan date to Script Properties |
| `getLastScanDate()` | Reads last scan date (defaults to 2 years ago) |
| `setLastScanId(idTag, email)` | Persists last message ID + email to Script Properties and AuditStatus sheet |

---

## Resumability Pattern

Apps Script has a ~6-minute execution limit. The pattern used:

1. Every message loop checks `Date.now() - startTime > MAX_EXECUTION_MS` (5.5 min)
2. On timeout: save `LAST_SCAN_ID`, `LAST_SCAN_EMAIL`, set `RESUME='true'`
3. Create a 1-minute time-based trigger pointing to `resumeFullAudit()`
4. On next execution: skip users/messages until resume point, then continue normally

---

## Run Instructions

1. Open the bound Google Spreadsheet → Extensions → Apps Script
2. For full domain audit: run `runFullAudit()`
3. For single-user audit: run `runSingleUserAudit()`
4. For deduplication: run `removeDuplicateFathomLinks()`
5. Monitor progress in `AuditStatus` sheet and Apps Script execution log
