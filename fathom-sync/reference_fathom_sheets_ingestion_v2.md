# Reference: Fathom → Google Sheets Ingestion Script (v2.1)

**Date:** 2026-03-25
**Type:** Legacy Windows Python script (retained for reference)
**File origin:** `C:\Users\Brian\Documents\GitHub\Fathom-Automation\` (Windows workstation)
**Purpose:** Predecessor to the current Fathom-Sync pipeline — polls a Google Sheet for Fathom links, scrapes metadata and downloads videos per row, then writes results back to the sheet.

---

## Overview

This script ran on a Windows workstation and formed the first generation of the Fathom automation. It combined:

1. **Google Sheets as the work queue** — rows contain Fathom links; the script processes any row missing a title or with a retryable status
2. **Playwright (Chrome)** — navigates to each Fathom recording, extracts title/summary, and triggers video download
3. **Service account DWD** — same `gam-project-gf5mq-97886701cbdd.json` credential used in current tooling, impersonating `brian.monte@yokly.gives`
4. **Polling loop** — runs every 5 minutes indefinitely, checking all worksheets in the spreadsheet

---

## Architecture

```
Google Sheet (GOOGLE_SHEET_ID)
    │  (gspread + DWD service account)
    ▼
main loop → for each worksheet
    │
    ├─ prepare_worksheet()     — ensure Status / Download Path columns exist
    ├─ filter pending rows     — missing title OR status in {NO_ACCESS, DIRECT_DL}
    │
    └─ process_link(page, context, url)
           │
           ├─ extract call_id from URL
           ├─ hit /access_request and /activate_download endpoints
           ├─ navigate to recording page, parse BeautifulSoup
           │     └─ extract: title (h2.tracking-tight), summary (p.mb-3...)
           ├─ browser_download()   → page.expect_download() on /download endpoint
           └─ direct_requests_download()  → HTTP fallback using Playwright cookies
                                           (used if browser download times out)
    │
    └─ ws.batch_update() — write title, summary, status, download path back to sheet
```

---

## Authentication Flow

### Playwright session (Fathom)

1. Check for saved auth state at `AUTH_STATE_FILE` (default: `fathom_auth_state.json`)
2. If valid: reuse — navigate to `fathom.video/home` and confirm session is live
3. If invalid / missing: open visible Chrome window for manual Google/Fathom login
4. After login: save session state to `AUTH_STATE_FILE` for future runs

**`USE_MANUAL_LOGIN=true` (default)** — user completes Google SSO in the browser window. The script polls `page.url` every 3 seconds (up to `LOGIN_TIMEOUT_SECONDS`, default 300s) without navigating away, so MFA/account chooser flows are not disrupted.

**`USE_MANUAL_LOGIN=false`** — attempts scripted Google email/password fill from `GOOGLE_EMAIL` / `GOOGLE_PASSWORD` env vars. Unreliable if Google shows a captcha or MFA challenge.

### Google Sheets (service account DWD)

```python
base_creds = service_account.Credentials.from_service_account_file(CREDENTIALS_FILE, scopes=[...])
delegated_creds = base_creds.with_subject(IMPERSONATE_USER)
gc = gspread.authorize(delegated_creds)
```

Scopes required: `spreadsheets`, `drive`.

---

## Key Configuration (env vars / constants)

| Variable | Default | Description |
|---|---|---|
| `GOOGLE_SHEET_ID` | `1nUq3HulUuQwnkPtTTbrREPguB6juVtICwwtlXlxD0fY` | Google Sheet containing Fathom links |
| `CREDENTIALS_FILE` | `gam-project-gf5mq-97886701cbdd.json` | Service account key path |
| `IMPERSONATE_USER` | `brian.monte@yokly.gives` | DWD subject for Sheets access |
| `ACCESS_REQUEST_EMAIL` | `brian.monte@yokly.gives` | Email passed to Fathom access-request endpoint |
| `FATHOM_LOGIN_EMAIL` | `brian.monte@yokly.gives` | Google account shown in SSO account chooser |
| `DOWNLOAD_DIR` | `C:\Users\Brian\Downloads` | Local download directory |
| `AUTH_STATE_FILE` | `fathom_auth_state.json` | Playwright session state file |
| `PLAYWRIGHT_CHANNEL` | `chrome` | Browser channel (`chrome`, `msedge`, or blank for bundled Chromium) |
| `HEADLESS` | `false` | Run headless (default visible for manual login) |
| `USE_MANUAL_LOGIN` | `true` | Wait for manual Google SSO vs. scripted fill |
| `LOGIN_TIMEOUT_SECONDS` | `300` | Max seconds to wait for manual login |

---

## Sheet Column Contract

| Column | Role |
|---|---|
| `FathomLink` | Input — Fathom recording URL |
| `Video Title` | Output — scraped from `h2.tracking-tight` |
| `Summary` | Output — scraped from `p.mb-3 text-sm font-normal` paragraphs |
| `Status` | Output — `SCRAPED` / `DIRECT_DL` / `NO_ACCESS` / `NO_LINK` |
| `Download Path` | Output — local file path of downloaded `.mp4` |

Rows are (re)processed if `Video Title` is empty **or** `Status` is in `{NO_ACCESS, DIRECT_DL}`.

---

## Download Logic

```
browser_download()
    page.expect_download() + page.goto({fathom_url}/download)
    → saves via Playwright download API → unique_path() to avoid overwrites
    → timeout: 120s

    if timeout / failure:
        direct_requests_download()
            → HTTP GET with Playwright session cookies
            → streams to __tmp_{uuid}.mp4, renames on success
            → status becomes DIRECT_DL
```

File naming: `{sanitized_title} - {call_id}.mp4`

---

## Status Values

| Status | Meaning |
|---|---|
| `SCRAPED` | Title extracted and browser download succeeded |
| `DIRECT_DL` | Browser download timed out; HTTP fallback succeeded |
| `NO_ACCESS` | Recording inaccessible (call_id not found, or all download methods failed) |
| `NO_LINK` | Row has no URL in the FathomLink column |

`NO_ACCESS` and `DIRECT_DL` are retried on subsequent polling cycles.

---

## Relationship to Current Pipeline

This script was the direct predecessor to `fathom_link_requester.py` and the `scraper.py` video download flow in the current Fathom-Sync pipeline. Key differences:

| Aspect | This script (v2.1) | Current pipeline |
|---|---|---|
| Work queue | Google Sheet | SQLite DB (`meetings` table) |
| Platform | Windows (Chrome) | Linux (Firefox headless) |
| Auth model | Manual login + session reuse | Cached session files per account (65+) |
| Download method | `expect_download()` → HTTP fallback | `expect_download()` → pre-flight 404 check |
| Scope | Single account (`brian.monte`) | 83 accounts |
| Scheduling | Polling loop (5 min) | Cron + webhook listener |
| Metadata storage | Google Sheet columns | SQLite + NAS JSON sidecars |

The access-request pattern (`/access_request`, `/activate_download` endpoints) from this script informed the design of `fathom_link_requester.py`. The session reuse pattern (`AUTH_STATE_FILE` → `storage_state`) is identical to the approach used in `browser.py`.
