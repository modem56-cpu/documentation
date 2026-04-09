# Fathom-Sync — Database Reference

**Last updated:** 2026-04-06
**Schema Version:** v2
**Engine:** SQLite

---

## Overview

The primary database file lives at `/mnt/fathom/fathom.db` (moved from root FS on 2026-04-06 to avoid disk-full conditions). The path is configured via the `FATHOM_DB_PATH` environment variable.

All tables use `TEXT` for timestamps (ISO 8601 UTC strings). Foreign key enforcement is enabled per connection (`PRAGMA foreign_keys = ON`).

**Current stats (as of 2026-04-06):**

| Metric | Value |
|--------|-------|
| Total meetings | 10,102 |
| With video | 3,019 (29.9%) |
| With transcript | 9,928 (98.3%) |
| With summary | 7,315 (72.4%) |
| Fully complete (V+T+S) | 1,863 (18.4%) |
| Active accounts | 83 |
| DB file size | ~31 MB |

---

## Tables

### `accounts`

Configured Fathom accounts. Mirrors `accounts.json` into the DB for query access and runtime state tracking.

| Column | Type | Description |
|--------|------|-------------|
| `email` | TEXT PK | Account email address |
| `display_name` | TEXT | Human-readable name |
| `api_key` | TEXT | Fathom API key |
| `google_password` | TEXT | Google SSO password (used by browser automation) |
| `session_file` | TEXT | Path to Playwright session state JSON |
| `active` | INTEGER (0/1) | Whether account is included in pipeline runs |
| `needs_reauth` | INTEGER (0/1) | Flagged when authentication has failed; account is skipped until cleared |
| `last_key_generated_at` | TEXT | ISO timestamp of last API key generation |
| `added_at` | TEXT | ISO timestamp of when account was added |

---

### `sync_state`

Per-account incremental sync cursor.

| Column | Type | Description |
|--------|------|-------------|
| `account_email` | TEXT PK | Account email |
| `last_synced_at` | TEXT | ISO timestamp of last successful sync window end |

The sync uses `last_synced_at - 1h` as the start of the next incremental fetch to avoid gaps at window boundaries.

---

### `meetings`

Core meeting records. Primary key is `call_id` (Fathom's immutable recording ID). This is the largest and most important table in the schema.

| Column | Type | Description |
|--------|------|-------------|
| `call_id` | TEXT PK | Fathom recording ID (immutable) |
| `title` | TEXT | Meeting title |
| `started_at` | TEXT | Recording start time (ISO UTC) |
| `duration_seconds` | INTEGER | Recording duration in seconds |
| `member_email` | TEXT | Email of the Fathom account that recorded the meeting |
| `member_name` | TEXT | Display name of the recorder |
| `fathom_url` | TEXT | Browser-facing URL (`https://fathom.video/calls/...`) |
| `raw_json` | TEXT | Full JSON snapshot from API response |
| `folder_path` | TEXT | Absolute NAS folder path for this meeting |
| `video_path` | TEXT | Absolute path to the downloaded `.mp4` file |
| `has_video` | INTEGER (0/1) | `1` = video file has been downloaded and validated |
| `has_transcript` | INTEGER (0/1) | `1` = transcript data has been synced |
| `has_summary` | INTEGER (0/1) | `1` = summary text has been synced |
| `accessible` | INTEGER (0/1) | `0` = skip this meeting; Fathom returned 403/404 or HLS playlist is empty |
| `match_method` | TEXT | Set by matcher (`exact` or `fuzzy`) when linking legacy files |
| `matched_at` | TEXT | When matcher linked a legacy file to this row |
| `video_downloaded_at` | TEXT | When `scraper.py` completed the video download |
| `synced_at` | TEXT | When this row was last written or updated |
| `account_email` | TEXT | Account email that owns/synced this meeting |
| `summary_text` | TEXT | Raw summary text (v1 schema; carried forward) |
| `neo4j_ingested_at` | TEXT | Timestamp if/when this meeting was ingested into Neo4j |

**Indexes:** `member_email`, `started_at`, `has_video`, `accessible`

---

### `attendees`

Meeting participants. One row per (meeting, attendee) pair.

| Column | Type | Description |
|--------|------|-------------|
| `id` | INTEGER PK | Auto-increment |
| `call_id` | TEXT | FK → `meetings.call_id` |
| `name` | TEXT | Attendee display name |
| `email` | TEXT | Attendee email (synthetic `__name__<name>` if no email available) |

**Unique constraint:** `(call_id, email)`

---

### `action_items`

Tasks extracted from meeting transcripts and AI summaries.

| Column | Type | Description |
|--------|------|-------------|
| `id` | INTEGER PK | Auto-increment |
| `call_id` | TEXT | FK → `meetings.call_id` |
| `text` | TEXT | Action item description |
| `assignee` | TEXT | Assigned person's name or email |
| `due_date` | TEXT | Due date if extracted (ISO date string) |

---

### `sync_runs`

History of pipeline execution runs started by `run.py`.

| Column | Type | Description |
|--------|------|-------------|
| `id` | INTEGER PK | Auto-increment run ID |
| `started_at` | TEXT | Run start time (ISO UTC) |
| `finished_at` | TEXT | Run completion time (ISO UTC) |
| `phase` | TEXT | Phase(s) executed in this run |
| `status` | TEXT | `running` / `success` / `partial` / `failed` |
| `error_message` | TEXT | Top-level error if run failed |

---

### `sync_run_accounts`

Per-account result within a sync run.

| Column | Type | Description |
|--------|------|-------------|
| `sync_run_id` | INTEGER | FK → `sync_runs.id` |
| `account_email` | TEXT | Account processed |
| `meetings_synced` | INTEGER | Meetings processed for this account |
| `errors` | INTEGER | Error count for this account in this run |

---

### `audit_links`

Gmail-sourced Fathom video links discovered by `gmail_fathom_auditor.py`. Populated by Phase 5 of every `run.py` execution.

| Column | Type | Description |
|--------|------|-------------|
| `scanned_email` | TEXT | The Gmail inbox that was scanned |
| `call_id` | TEXT | Fathom call ID extracted from the link (may be NULL if regex fails) |
| `fathom_link` | TEXT | Canonical Fathom URL (`https://fathom.video/calls/{id}`) |
| `sent_date` | TEXT | ISO timestamp of when the email was sent |
| `scan_timestamp` | TEXT | ISO UTC timestamp of when this row was inserted |
| `sender` | TEXT | `From` header of the email containing the link |
| `recipients` | TEXT | Combined `To`, `Cc`, `Bcc` headers |
| `message_id` | TEXT | Gmail message ID |

**Unique constraint:** `(scanned_email, fathom_link, message_id)` — re-scanning the same inbox is safe.

---

## Key Flags Explained

| Flag | Values | Meaning |
|------|--------|---------|
| `has_video` | 0 / 1 | `0` = video not yet downloaded; `1` = MP4 file present on NAS and validated |
| `has_transcript` | 0 / 1 | `0` = transcript not synced; `1` = transcript data present in DB |
| `has_summary` | 0 / 1 | `0` = summary not synced; `1` = AI summary text present in DB |
| `accessible` | 1 / 0 | `1` = meeting is eligible for download attempts; `0` = permanently skip (empty HLS playlist, 403/404 from Fathom, or recording deleted on Fathom's side) |

A meeting is **fully complete** when `has_video=1 AND has_transcript=1 AND has_summary=1`.

---

## Useful SQL Queries

**Count meetings by account with coverage breakdown:**
```sql
SELECT member_email,
       COUNT(*) AS total,
       SUM(has_video) AS with_video,
       SUM(has_transcript) AS with_transcript,
       SUM(has_summary) AS with_summary,
       ROUND(100.0 * SUM(has_video AND has_transcript AND has_summary) / COUNT(*), 1) AS pct_complete
FROM meetings
GROUP BY member_email
ORDER BY total DESC;
```

**Meetings missing video (eligible for download):**
```sql
SELECT call_id, title, started_at, member_email, folder_path
FROM meetings
WHERE has_video = 0 AND accessible = 1
ORDER BY started_at DESC;
```

**Overall completion rate:**
```sql
SELECT
    COUNT(*) AS total_meetings,
    SUM(has_video) AS with_video,
    SUM(has_transcript) AS with_transcript,
    SUM(has_summary) AS with_summary,
    SUM(CASE WHEN has_video=1 AND has_transcript=1 AND has_summary=1 THEN 1 ELSE 0 END) AS fully_complete
FROM meetings;
```

**Meetings marked inaccessible:**
```sql
SELECT call_id, title, member_email, synced_at
FROM meetings
WHERE accessible = 0
ORDER BY synced_at DESC;
```

**Recent sync runs:**
```sql
SELECT id, started_at, finished_at, phase, status, error_message
FROM sync_runs
ORDER BY started_at DESC
LIMIT 10;
```

---

## Schema Migration Notes

`run.py` auto-detects the old v1 schema (presence of column `recording_id` in `meetings`) and migrates in place:

- `meetings.recording_id` → `meetings.call_id`
- `attendees.recording_id` → `attendees.call_id`
- `action_items.recording_id` → `action_items.call_id`
- `accounts.last_synced_at` → moved to dedicated `sync_state` table
- Adds new tables: `sync_runs`, `sync_run_accounts`

A backup is created automatically before migration begins. No manual steps are required.

---

## DB Backup

Automatic backups run as Phase 4 of every pipeline execution. Snapshots are stored at `/mnt/fathom/_db_backup/` with a rolling window of 30 files. Files are named `fathom_YYYY-MM-DD.db`.

Manual backup:
```bash
python backup.py
python backup.py --db /mnt/fathom/fathom.db --dir /mnt/fathom/_db_backup/
```
