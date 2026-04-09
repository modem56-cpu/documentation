# Workflow: Gmail Audit → Access Check → Video Download

**Date:** 2026-03-26
**Use Case:** Recover Fathom video recordings for a specific user account by scanning their Gmail, verifying access, and downloading owned videos to NAS.
**Current Subject:** `yzhiel.montero@yokly.gives` (Yzhiel Montero) — complete. Same workflow applies to any account.

---

## Overview

```
┌─────────────────────────────────────────────────────────────┐
│  STEP 1 — Gmail Scan (DWD, no browser)                      │
│  fathom_link_requester.py  Phase 1                          │
│  → Scans Gmail for Fathom links via service account         │
│  → Writes:  fathom_links_found.csv                          │
└──────────────────────────┬──────────────────────────────────┘
                           │  74 unique links found
                           ▼
┌─────────────────────────────────────────────────────────────┐
│  STEP 2 — Access Verification (browser)                     │
│  fathom_link_requester.py  Phase 2                          │
│  → Opens Playwright browser as Yzhiel                       │
│  → Navigates to each link                                   │
│  → Clicks "Request Access" if button present                │
│  → Result: 74/74 already accessible — 0 requests needed     │
└──────────────────────────┬──────────────────────────────────┘
                           │  All links viewable by session
                           ▼
┌─────────────────────────────────────────────────────────────┐
│  STEP 3 — Video Download (CSV-driven, one browser context)  │
│  scraper.py --csv fathom_links_found.csv                    │
│  → Pre-flight GET /download per link                        │
│  → 200/302 → browser_download() → HTTP fallback if needed   │
│  → 404 → HLS fallback: yt-dlp {url}/video.m3u8             │
│         → still fails → not_owner                           │
│  → Saves:  {NAS}/{MemberName}/{YYYY-MM}/                    │
│              {date} - {call_id} - {Title}/{call_id}.mp4     │
│  → Updates: fathom_links_found.csv (download_status column) │
│  → Updates: fathom.db (has_video=1, video_path)             │
│  → Generates: scrape_report_{timestamp}.html in ./reports/  │
└─────────────────────────────────────────────────────────────┘
```

---

## Current State (as of 2026-03-26)

| Metric | Value |
|---|---|
| Gmail messages scanned | 111 |
| Unique Fathom links found | 74 |
| Links written to CSV | 74 (`fathom_links_found.csv`) |
| Access check result | 74/74 `has_access` — 0 requests submitted |
| Meetings in DB (Yzhiel) | 70 |
| Videos downloaded via DB (prior runs) | 2 |
| Step 3 CSV scrape result | 74/74 `not_owner` — 0 downloaded |
| CSV status columns populated | ✓ Complete — all rows have `download_status` |

### Step 3 findings

All 74 links in Yzhiel's Gmail resolved to `not_owner`. She was an **attendee** on all of these meetings — the recordings were owned by other people. The 2 videos already on NAS were downloaded in a prior DB-driven run (those meetings were in the DB with Yzhiel as the recording owner).

**Why some links showed slow failure (4 min each instead of instant):**
4 links (call_ids: 606157112, 587830027, 584209151, 572069308) returned HTTP 200 on the pre-flight GET but served an 18.2 KB HTML response body (a redirect/access-check page), not an actual MP4. The browser download then timed out twice (2 × 120s) before the HTTP fallback confirmed the file was too small. These are still correctly classified as `not_owner` — just slower to detect.

**Conclusion:** Yzhiel's owned recordings are already captured. The Gmail links are all from meetings she attended but did not record herself.

---

## Step-by-Step Commands

### Prerequisites

```bash
cd /home/fathom-admin/fathom-sync
export FATHOM_DB_PATH=/home/fathom-admin/fathom.db
PYTHON=/home/fathom-admin/venv/bin/python
```

---

### Step 1 — Gmail Scan

Scans the user's Gmail for all Fathom video links using Google service account domain-wide delegation (DWD). No browser needed — no login, no 2FA.

```bash
$PYTHON fathom_link_requester.py \
  --account yzhiel.montero@yokly.gives \
  --since 2024-01-01 \
  --dry-run       # preview only (remove --dry-run to write CSV)
```

**Without dry-run — writes `fathom_links_found.csv`:**
```bash
$PYTHON fathom_link_requester.py \
  --account yzhiel.montero@yokly.gives \
  --since 2024-01-01
```

**Output:** `fathom_links_found.csv`

| Column | Description |
|---|---|
| `email` | Account whose Gmail was scanned |
| `fathom_link` | Full Fathom recording URL |
| `sent_date` | Date of the email containing this link |
| `sender` | Email sender (usually `no-reply@fathom.video`) |
| `message_id` | Gmail message ID |

**To re-run with the full domain audit CSV instead:**
```bash
$PYTHON gmail_fathom_auditor.py --account yzhiel.montero@yokly.gives --since 2024-01-01
# Output: fathom_audit_links.csv (additional columns: event, scan_timestamp, recipients)
```

---

### Step 2 — Access Verification (browser)

Opens one Playwright Firefox browser as the user, navigates to each link, and clicks "Request Access" if a restricted recording is found.

**If `fathom_links_found.csv` already exists (skip re-scan):**
```bash
$PYTHON fathom_link_requester.py \
  --account yzhiel.montero@yokly.gives \
  --skip-scan
```

**Full run (scan + access check in one command):**
```bash
$PYTHON fathom_link_requester.py \
  --account yzhiel.montero@yokly.gives \
  --since 2024-01-01
```

**Result:** `Requested: N  |  Has access: M  |  Login failed: 0`

> If login fails: Playwright Firefox binary may need reinstalling.
> Fix: `/home/fathom-admin/venv/bin/playwright install firefox`

---

### Step 3 — Video Download (CSV-driven)

Opens **one browser context** for the account, processes all 74 links from the CSV, and downloads videos the account owns. Non-owned recordings are excluded immediately via 404 pre-flight.

```bash
$PYTHON scraper.py \
  --csv fathom_links_found.csv \
  --account yzhiel.montero@yokly.gives
```

**What happens per link:**

| Pre-flight result | Action | CSV status written |
|---|---|---|
| HTTP 200/302 | Trigger browser download → HTTP fallback if needed | `downloaded` / `already_downloaded` / `failed` |
| HTTP 404 | Try HLS fallback (`yt-dlp {url}/video.m3u8`) | `downloaded` if HLS succeeds, else `not_owner` |
| Empty response | Skip immediately | `not_owner` |

**Download flow (on 200/302):**
1. `page.expect_download()` — browser intercepts MP4 file download (up to 2 attempts)
2. If browser download times out → HTTP GET fallback using Playwright session cookies
3. Validate file ≥ 5 MB — reject and remove if too small
4. Rename from `{call_id}.mp4.part` → `{call_id}.mp4`

**HLS fallback (on 404):**
1. Export Playwright session cookies to Netscape format (session cookies get far-future expiry so yt-dlp doesn't skip them)
2. Run: `yt-dlp --cookies {netscape_file} {fathom_url}/video.m3u8 -o {part_path}`
3. Validate file ≥ 5 MB — if passes, treat as downloaded
4. Used for accounts on Fathom plans that do not expose the `/download` MP4 endpoint (e.g., `aida.manoso@yokly.gives`)

**CSV status values:**

| Status | Meaning |
|---|---|
| `downloaded` | Video saved to NAS successfully |
| `already_downloaded` | File already existed on disk — skipped |
| `not_owner` | `/download` returned 404/empty — attendee, not recorder |
| `skipped` | Could not extract call_id, or no matching account |
| `failed` | Session invalid or unexpected error |

**Video filename format:**
```
Filename:   {call_id}.mp4
            e.g.  129871522.mp4

NAS path:   /mnt/fathom/{DisplayName}/{YYYY-MM}/
              {YYYY-MM-DD} - {call_id} - {Sanitized Title}/
                {call_id}.mp4

Example:    /mnt/fathom/Yzhiel Montero/2026-03/
              2026-03-13 - 129871522 - Impromptu Google Meet Meeting/
                129871522.mp4
```

**After the run, check `fathom_links_found.csv` — three new columns added:**
- `download_status` — one of the values above
- `video_path` — full NAS path to the MP4
- `video_filename` — just `{call_id}.mp4`

---

### Optional: DB-driven scrape (run.py Phase 3 equivalent)

If the meetings are already in the DB (synced via API), use the DB-driven mode instead of CSV:

```bash
FATHOM_DB_PATH=/home/fathom-admin/fathom.db \
  $PYTHON run.py --account yzhiel.montero@yokly.gives --scrape-only --no-backup
```

This queries `meetings WHERE has_video=0 AND accessible=1 AND folder_path IS NOT NULL` and downloads each.

---

## Key Concepts

### Why most links show `not_owner`
Fathom sends email notifications to everyone in a meeting. The CSV contains links from **all** Fathom emails in the inbox — recordings that Yzhiel attended but didn't record herself. The `/download` endpoint only serves the MP4 to the account that **owned** the recording (had Fathom running). All others get 404.

### Access vs. Download
- **Access** (`has_access`) = can view the recording page in the browser ✓
- **Download** (`downloaded`) = can download the raw MP4 file via `/download` — only the owner can do this ✓

### Session reuse
Step 2 and Step 3 both use Yzhiel's cached Playwright session at:
`/home/fathom-admin/fathom-sync/sessions/yzhiel.montero@yokly.gives.json`

If the session expires, re-authenticate:
```bash
$PYTHON api_key_generator.py --account yzhiel.montero@yokly.gives
```

### CSV file locations

| File | Source | Rows |
|---|---|---|
| `fathom_links_found.csv` | `fathom_link_requester.py` (single user) | 74 (Yzhiel) |
| `fathom_audit_links.csv` | `gmail_fathom_auditor.py` (full domain) | 2,920 (all users) |

---

## Running Against All Accounts (Full Domain)

To run the full workflow across all 83 accounts using the domain audit CSV:

```bash
# Step 1 — scan all domain users
$PYTHON gmail_fathom_auditor.py --since 2024-01-01
# → writes fathom_audit_links.csv (2,920+ rows across all users)

# Step 2 — request access for all restricted links
# (run per-account or adapt fathom_link_requester.py for multi-account)

# Step 3 — download owned videos for all accounts
$PYTHON scraper.py --csv fathom_audit_links.csv
# → processes each account's links in one browser context per account
# → updates fathom_audit_links.csv with download_status per row
```

---

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `Executable doesn't exist` on Firefox launch | Playwright updated, binary not downloaded | `playwright install firefox` |
| `Session invalid` — all links skipped | Cached session expired | Delete stale session file (`rm sessions/{email}.json`), then re-run `api_key_generator.py --account {email}` for a fresh Google SSO login |
| Session appears valid but download fails | `generate_api_key()` navigates to `/app` (no expiry redirect); scraper uses `/home` (redirects when expired) — they disagree | Delete the session file and re-authenticate as above |
| All links show `not_owner` | User is attendee on all meetings — expected | Check with the account that hosted the meeting |
| 404 pre-flight and HLS fallback also fails | No `/download` endpoint and no `video.m3u8` stream available | Recording is not accessible from this account |
| CSV not updated after run | Run was interrupted before first flush | Re-run; already-processed rows retain status |
| `database is locked` | Two processes writing to fathom.db | Kill the other process first |
| `ModuleNotFoundError: dotenv` | Using system Python not venv | Use `/home/fathom-admin/venv/bin/python` |
| Many leftover `/tmp/playwright_firefoxdev_profile-*` dirs | Previous crash before cleanup | `rm -rf /tmp/playwright_firefoxdev_profile-*` (current code cleans automatically) |
