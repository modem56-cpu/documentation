# Reference: Fathom Access Requester (Selenium + Google Sheets)

**Date:** 2026-03-25
**Type:** Python — Selenium + gspread
**Purpose:** Read Fathom video links from a Google Sheet, navigate to each link via Chrome, and automatically click "Request Access" for links the user cannot view

---

## Overview

Reads all rows from the `yzhiel.montero` worksheet, navigates Chrome to each `FathomLink`, handles Google SSO if prompted, and clicks the "Request Access" button on any restricted Fathom recording.

---

## Configuration

| Constant | Value | Description |
|---|---|---|
| `GOOGLE_SHEET_ID` | `1nUq3HulUuQwnkPtTTbrREPguB6juVtICwwtlXlxD0fY` | Target spreadsheet |
| `WORKSHEET_NAME` | `yzhiel.montero` | Sheet tab to read links from |
| `CREDENTIALS_FILE` | `gam-project-gf5mq-97886701cbdd.json` | Service account key file |
| `IMPERSONATED_USER` | `brian.monte@yokly.gives` | DWD impersonation target for Sheets auth |
| `LINK_COL` | `FathomLink` | Column header containing Fathom URLs |
| `CHROME_BINARY_LOCATION` | Chrome exe path | Chrome binary |
| `CHROME_USER_DATA_PARENT` | `ChromeAutomation` dir | Chrome user data root |
| `CHROME_PROFILE_DIR` | `Profile 6` | Chrome profile with existing Fathom session |
| `GOOGLE_EMAIL` | env `GOOGLE_EMAIL` | Google account for SSO (fallback: `IMPERSONATED_USER`) |
| `GOOGLE_PASSWORD` | env `GOOGLE_PASSWORD` | Google account password for SSO |

---

## Authentication

### Google Sheets (API)
Uses service account DWD impersonating `brian.monte@yokly.gives`:
```python
Credentials.from_service_account_file(
    CREDENTIALS_FILE,
    scopes=["spreadsheets", "drive"],
    subject=IMPERSONATED_USER,
)
```

### Fathom Website (Browser)
Uses an existing Chrome profile (`Profile 6`) which is expected to already have an active Fathom/Google session. Google SSO flow is only triggered if the page presents a "Sign in with Google" button.

---

## Workflow

```
Startup
  │
  ├── Authenticate Google Sheets via service account DWD
  │   └── open spreadsheet → worksheet "yzhiel.montero"
  │
  ├── Read all records from worksheet
  │   └── validate "FathomLink" column exists in header row
  │
  └── Launch Chrome (Selenium)
        └── reuse existing profile Profile 6
            (carries saved Fathom/Google session cookies)

For each row in worksheet:
  │
  ├── Read FathomLink value — skip if empty
  │
  ├── driver.get(link)          ← navigate to Fathom recording
  │
  ├── Check for "Sign in with Google" button  [ELEMENT_WAIT_TIMEOUT = 10s]
  │   │
  │   ├── Found:
  │   │   ├── Click button
  │   │   ├── Switch to popup window (if opened)
  │   │   │
  │   │   ├── Step 1 — Identifier page (/signin/identifier)
  │   │   │   ├── Fill email (GOOGLE_EMAIL)
  │   │   │   └── Click "Next" (#identifierNext)
  │   │   │
  │   │   ├── Step 2 — Password page (/challenge/pwd)
  │   │   │   ├── Fill password (GOOGLE_PASSWORD)
  │   │   │   └── Click "Next" (#passwordNext)
  │   │   │
  │   │   └── Close popup → switch back to main window
  │   │
  │   └── Not found: already authenticated — continue
  │
  └── Check for "Request Access" button  [ELEMENT_WAIT_TIMEOUT = 10s]
      │
      ├── Found:
      │   └── Click button
      │       └── Fathom sends access request to recording owner
      │
      └── Not found: already has access or page not restricted — skip

Cleanup
  └── driver.quit()
```

---

## Helper: `_maybe_switch_to_new_window(driver, original_handle, timeout=3)`

Polls `driver.window_handles` for up to `timeout` seconds. If a new window/popup appears, switches focus to it. Returns `True` if switched, `False` if no popup appeared.

Used after clicking "Sign in with Google" to handle Google OAuth popup windows.

---

## Key Timeouts

| Constant | Value | Used For |
|---|---|---|
| `PAGE_LOAD_TIMEOUT` | 30s | `driver.set_page_load_timeout` |
| `ELEMENT_WAIT_TIMEOUT` | 10s | WebDriverWait for buttons |

---

## Error Handling

| Exception | Handling |
|---|---|
| `TimeoutException` on page load | Log warning, skip row |
| `WebDriverException` on navigate | Log warning, skip row |
| `TimeoutException` on SSO button | Log info (not present), continue to Request Access check |
| `TimeoutException` on Request Access | Log info (not present or already has access), skip |
| Any unexpected exception | Log warning, continue loop |

---

## Notes

- Script does **not** update the Google Sheet — it only reads links and performs browser actions
- Chrome headless mode is commented out (`# chrome_opts.add_argument("--headless=new")`) — runs with visible browser window
- `GOOGLE_PASSWORD` should be set as an environment variable, not hardcoded
- This script is intended to be run manually or on-demand, not as a scheduled pipeline
