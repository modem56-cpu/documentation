"""
SQLite database setup and helpers for fathom-sync.

Schema (v2):
  accounts          - configured Fathom accounts
  sync_state        - per-account last-synced timestamp
  meetings          - meeting metadata + transcript/summary (call_id PK)
  attendees         - meeting participants (call_id FK)
  action_items      - action items extracted from meetings (call_id FK)
  sync_runs         - history of sync pipeline executions
  sync_run_accounts - per-account results within a sync run
"""

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Generator, Optional


# ---------------------------------------------------------------------------
# New (v2) schema DDL
# ---------------------------------------------------------------------------

DDL_V2 = """
CREATE TABLE IF NOT EXISTS accounts (
    email               TEXT PRIMARY KEY,
    display_name        TEXT NOT NULL DEFAULT '',
    api_key             TEXT,
    google_password     TEXT,
    session_file        TEXT,
    active              INTEGER NOT NULL DEFAULT 1,
    needs_reauth        INTEGER NOT NULL DEFAULT 0,
    last_key_generated_at TEXT,
    added_at            TEXT DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE TABLE IF NOT EXISTS sync_state (
    account_email   TEXT PRIMARY KEY,
    last_synced_at  TEXT
);

CREATE TABLE IF NOT EXISTS meetings (
    call_id                 TEXT PRIMARY KEY,
    title                   TEXT,
    started_at              TEXT,
    duration_seconds        INTEGER,
    member_email            TEXT,
    member_name             TEXT,
    fathom_url              TEXT,
    raw_json                TEXT,
    transcript_json         TEXT,
    summary_json            TEXT,
    folder_path             TEXT,
    video_path              TEXT,
    has_video               INTEGER NOT NULL DEFAULT 0,
    has_transcript          INTEGER NOT NULL DEFAULT 0,
    has_summary             INTEGER NOT NULL DEFAULT 0,
    accessible              INTEGER NOT NULL DEFAULT 1,
    match_method            TEXT,
    matched_at              TEXT,
    video_downloaded_at     TEXT,
    synced_at               TEXT,
    -- legacy columns kept for backward compat with existing data
    account_email           TEXT,
    summary_text            TEXT,
    neo4j_ingested_at       TEXT
);

CREATE TABLE IF NOT EXISTS attendees (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    call_id     TEXT NOT NULL,
    name        TEXT,
    email       TEXT,
    UNIQUE (call_id, email)
);

CREATE TABLE IF NOT EXISTS action_items (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    call_id             TEXT NOT NULL,
    description         TEXT NOT NULL,
    assignee_name       TEXT,
    assignee_email      TEXT,
    completed           INTEGER NOT NULL DEFAULT 0,
    user_generated      INTEGER NOT NULL DEFAULT 0,
    recording_timestamp TEXT,
    playback_url        TEXT,
    created_at          TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at          TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (call_id, description)
);

CREATE TABLE IF NOT EXISTS sync_runs (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at          TEXT NOT NULL,
    completed_at        TEXT,
    status              TEXT NOT NULL DEFAULT 'running',
    total_accounts      INTEGER NOT NULL DEFAULT 0,
    total_meetings      INTEGER NOT NULL DEFAULT 0,
    total_errors        INTEGER NOT NULL DEFAULT 0,
    accounts_success    INTEGER NOT NULL DEFAULT 0,
    accounts_partial    INTEGER NOT NULL DEFAULT 0,
    accounts_failed     INTEGER NOT NULL DEFAULT 0,
    meetings_new        INTEGER NOT NULL DEFAULT 0,
    videos_downloaded   INTEGER NOT NULL DEFAULT 0,
    duration_seconds    INTEGER,
    report_path         TEXT,
    notes               TEXT
);

CREATE TABLE IF NOT EXISTS sync_run_accounts (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id              INTEGER NOT NULL REFERENCES sync_runs(id),
    account_email       TEXT NOT NULL,
    status              TEXT NOT NULL DEFAULT 'pending',
    meetings_processed  INTEGER NOT NULL DEFAULT 0,
    meetings_new        INTEGER NOT NULL DEFAULT 0,
    meetings_inaccessible INTEGER NOT NULL DEFAULT 0,
    videos_downloaded   INTEGER NOT NULL DEFAULT 0,
    action_required     TEXT,
    started_at          TEXT,
    completed_at        TEXT
);
"""


# ---------------------------------------------------------------------------
# Migration helpers (v1 → v2)
# ---------------------------------------------------------------------------

def _needs_migration(conn: sqlite3.Connection) -> bool:
    """Return True if the DB still has the old v1 schema (recording_id based)."""
    cols = [r[1] for r in conn.execute("PRAGMA table_info(meetings)").fetchall()]
    return "recording_id" in cols and "call_id" not in cols


def _run_migration(conn: sqlite3.Connection) -> None:
    """
    Migrate v1 schema to v2 in a single transaction.

    - meetings: rename recording_id → call_id, add new columns
    - attendees: rename recording_id → call_id, drop account_email/is_external
    - action_items: rename recording_id → call_id, drop account_email
    - sync_state: extract last_synced_at from accounts table
    - accounts: rebuild with new schema preserving email/name/api_key
    """
    print("Migrating database schema from v1 to v2...")
    now = _now_iso()

    conn.executescript(f"""
        BEGIN;

        -- Save old accounts data
        CREATE TABLE IF NOT EXISTS _accounts_old AS SELECT * FROM accounts;

        -- Rebuild accounts table (new schema)
        DROP TABLE accounts;
        CREATE TABLE accounts (
            email               TEXT PRIMARY KEY,
            display_name        TEXT NOT NULL DEFAULT '',
            api_key             TEXT,
            google_password     TEXT,
            session_file        TEXT,
            active              INTEGER NOT NULL DEFAULT 1,
            needs_reauth        INTEGER NOT NULL DEFAULT 0,
            last_key_generated_at TEXT,
            added_at            TEXT DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
        );
        INSERT INTO accounts (email, display_name, api_key)
        SELECT
            email,
            COALESCE(name, ''),
            COALESCE(api_key, '')
        FROM _accounts_old;

        -- Create sync_state and copy last_synced_at BEFORE dropping _accounts_old
        CREATE TABLE IF NOT EXISTS sync_state (
            account_email   TEXT PRIMARY KEY,
            last_synced_at  TEXT
        );
        INSERT OR IGNORE INTO sync_state (account_email, last_synced_at)
        SELECT email, last_synced_at FROM _accounts_old
        WHERE last_synced_at IS NOT NULL;

        DROP TABLE _accounts_old;

        -- Migrate meetings: recording_id → call_id
        ALTER TABLE meetings RENAME TO _meetings_old;
        CREATE TABLE meetings (
            call_id                 TEXT PRIMARY KEY,
            title                   TEXT,
            started_at              TEXT,
            duration_seconds        INTEGER,
            member_email            TEXT,
            member_name             TEXT,
            fathom_url              TEXT,
            raw_json                TEXT,
            transcript_json         TEXT,
            summary_json            TEXT,
            folder_path             TEXT,
            video_path              TEXT,
            has_video               INTEGER NOT NULL DEFAULT 0,
            has_transcript          INTEGER NOT NULL DEFAULT 0,
            has_summary             INTEGER NOT NULL DEFAULT 0,
            accessible              INTEGER NOT NULL DEFAULT 1,
            match_method            TEXT,
            matched_at              TEXT,
            video_downloaded_at     TEXT,
            synced_at               TEXT,
            account_email           TEXT,
            summary_text            TEXT
        );
        INSERT INTO meetings (
            call_id, title, started_at, duration_seconds,
            member_email, member_name, raw_json, account_email, summary_text
        )
        SELECT
            recording_id,
            title,
            recording_start,
            CASE WHEN duration_minutes IS NOT NULL THEN duration_minutes * 60 ELSE NULL END,
            recorded_by_email,
            recorded_by_name,
            raw_json,
            account_email,
            COALESCE(summary, NULL)
        FROM _meetings_old;
        DROP TABLE _meetings_old;

        -- Migrate attendees: recording_id → call_id
        ALTER TABLE attendees RENAME TO _attendees_old;
        CREATE TABLE attendees (
            id      INTEGER PRIMARY KEY AUTOINCREMENT,
            call_id TEXT NOT NULL,
            name    TEXT,
            email   TEXT,
            UNIQUE (call_id, email)
        );
        INSERT OR IGNORE INTO attendees (call_id, name, email)
        SELECT recording_id, name, email FROM _attendees_old;
        DROP TABLE _attendees_old;

        -- Migrate action_items: recording_id → call_id
        ALTER TABLE action_items RENAME TO _action_items_old;
        CREATE TABLE action_items (
            id                  INTEGER PRIMARY KEY AUTOINCREMENT,
            call_id             TEXT NOT NULL,
            description         TEXT NOT NULL,
            assignee_name       TEXT,
            assignee_email      TEXT,
            completed           INTEGER NOT NULL DEFAULT 0,
            recording_timestamp TEXT,
            playback_url        TEXT,
            created_at          TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at          TEXT NOT NULL DEFAULT (datetime('now')),
            UNIQUE (call_id, description)
        );
        INSERT OR IGNORE INTO action_items (
            call_id, description, assignee_name, assignee_email,
            completed, recording_timestamp, playback_url, created_at, updated_at
        )
        SELECT
            recording_id, description, assignee_name, assignee_email,
            completed, recording_timestamp, playback_url,
            COALESCE(created_at, '{now}'),
            COALESCE(updated_at, '{now}')
        FROM _action_items_old;
        DROP TABLE _action_items_old;

        -- New tables
        CREATE TABLE IF NOT EXISTS sync_runs (
            id                  INTEGER PRIMARY KEY AUTOINCREMENT,
            started_at          TEXT NOT NULL,
            completed_at        TEXT,
            status              TEXT NOT NULL DEFAULT 'running',
            total_accounts      INTEGER NOT NULL DEFAULT 0,
            total_meetings      INTEGER NOT NULL DEFAULT 0,
            total_errors        INTEGER NOT NULL DEFAULT 0,
            accounts_success    INTEGER NOT NULL DEFAULT 0,
            accounts_partial    INTEGER NOT NULL DEFAULT 0,
            accounts_failed     INTEGER NOT NULL DEFAULT 0,
            meetings_new        INTEGER NOT NULL DEFAULT 0,
            videos_downloaded   INTEGER NOT NULL DEFAULT 0,
            duration_seconds    INTEGER,
            report_path         TEXT,
            notes               TEXT
        );
        CREATE TABLE IF NOT EXISTS sync_run_accounts (
            id                    INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id                INTEGER NOT NULL REFERENCES sync_runs(id),
            account_email         TEXT NOT NULL,
            status                TEXT NOT NULL DEFAULT 'pending',
            meetings_processed    INTEGER NOT NULL DEFAULT 0,
            meetings_new          INTEGER NOT NULL DEFAULT 0,
            meetings_inaccessible INTEGER NOT NULL DEFAULT 0,
            videos_downloaded     INTEGER NOT NULL DEFAULT 0,
            action_required       TEXT,
            started_at            TEXT,
            completed_at          TEXT
        );

        COMMIT;
    """)

    print("Migration complete.")


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

_MEETINGS_NEW_COLS = [
    ("fathom_url",          "TEXT"),
    ("summary_json",        "TEXT"),
    ("video_path",          "TEXT"),
    ("has_transcript",      "INTEGER NOT NULL DEFAULT 0"),
    ("has_summary",         "INTEGER NOT NULL DEFAULT 0"),
    ("accessible",          "INTEGER NOT NULL DEFAULT 1"),
    ("match_method",        "TEXT"),
    ("matched_at",          "TEXT"),
    ("synced_at",           "TEXT"),
    ("neo4j_ingested_at",   "TEXT"),
]

_ACCOUNTS_NEW_COLS = [
    ("google_password",         "TEXT"),
    ("session_file",            "TEXT"),
    ("active",                  "INTEGER NOT NULL DEFAULT 1"),
    ("needs_reauth",            "INTEGER NOT NULL DEFAULT 0"),
    ("last_key_generated_at",   "TEXT"),
]

_SYNC_RUNS_NEW_COLS = [
    ("completed_at",        "TEXT"),
    ("accounts_success",    "INTEGER NOT NULL DEFAULT 0"),
    ("accounts_partial",    "INTEGER NOT NULL DEFAULT 0"),
    ("accounts_failed",     "INTEGER NOT NULL DEFAULT 0"),
    ("meetings_new",        "INTEGER NOT NULL DEFAULT 0"),
    ("videos_downloaded",   "INTEGER NOT NULL DEFAULT 0"),
    ("duration_seconds",    "INTEGER"),
]

_ACTION_ITEMS_NEW_COLS = [
    ("user_generated", "INTEGER NOT NULL DEFAULT 0"),
]

_SYNC_RUN_ACCOUNTS_NEW_COLS = [
    ("meetings_processed",    "INTEGER NOT NULL DEFAULT 0"),
    ("meetings_new",          "INTEGER NOT NULL DEFAULT 0"),
    ("meetings_inaccessible", "INTEGER NOT NULL DEFAULT 0"),
    ("videos_downloaded",     "INTEGER NOT NULL DEFAULT 0"),
    ("action_required",       "TEXT"),
    ("completed_at",          "TEXT"),
]


def _add_missing_columns(conn: sqlite3.Connection) -> None:
    """Idempotent: add any columns that don't yet exist on existing databases."""
    meetings_cols = {r[1] for r in conn.execute("PRAGMA table_info(meetings)").fetchall()}
    for col, col_type in _MEETINGS_NEW_COLS:
        if col not in meetings_cols:
            conn.execute(f"ALTER TABLE meetings ADD COLUMN {col} {col_type}")

    accounts_cols = {r[1] for r in conn.execute("PRAGMA table_info(accounts)").fetchall()}
    for col, col_type in _ACCOUNTS_NEW_COLS:
        if col not in accounts_cols:
            conn.execute(f"ALTER TABLE accounts ADD COLUMN {col} {col_type}")

    sync_runs_cols = {r[1] for r in conn.execute("PRAGMA table_info(sync_runs)").fetchall()}
    for col, col_type in _SYNC_RUNS_NEW_COLS:
        if col not in sync_runs_cols:
            conn.execute(f"ALTER TABLE sync_runs ADD COLUMN {col} {col_type}")

    action_items_cols = {r[1] for r in conn.execute("PRAGMA table_info(action_items)").fetchall()}
    for col, col_type in _ACTION_ITEMS_NEW_COLS:
        if col not in action_items_cols:
            conn.execute(f"ALTER TABLE action_items ADD COLUMN {col} {col_type}")

    sra_cols = {r[1] for r in conn.execute("PRAGMA table_info(sync_run_accounts)").fetchall()}
    for col, col_type in _SYNC_RUN_ACCOUNTS_NEW_COLS:
        if col not in sra_cols:
            conn.execute(f"ALTER TABLE sync_run_accounts ADD COLUMN {col} {col_type}")

    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_meetings_member_email ON meetings(member_email)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_meetings_started_at ON meetings(started_at)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_meetings_has_video ON meetings(has_video)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_meetings_accessible ON meetings(accessible)"
    )


def init_db(db_path: str) -> None:
    """Create tables (v2 schema). Run migration if v1 schema detected."""
    with sqlite3.connect(db_path) as conn:
        needs_mig = _needs_migration(conn)
        if needs_mig:
            _run_migration(conn)
        conn.executescript(DDL_V2)
        _add_missing_columns(conn)
        conn.commit()
    print(f"Database ready: {db_path}")


@contextmanager
def get_conn(db_path: str) -> Generator[sqlite3.Connection, None, None]:
    """Context manager that yields a sqlite3 connection with row_factory set."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------------------
# Account helpers
# ---------------------------------------------------------------------------

def upsert_account(
    conn: sqlite3.Connection,
    email: str,
    display_name: str,
    api_key: Optional[str] = None,
    google_password: Optional[str] = None,
    session_file: Optional[str] = None,
    active: bool = True,
    needs_reauth: bool = False,
) -> None:
    conn.execute(
        """
        INSERT INTO accounts (
            email, display_name, api_key, google_password,
            session_file, active, needs_reauth
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(email) DO UPDATE SET
            display_name    = excluded.display_name,
            api_key         = COALESCE(excluded.api_key, accounts.api_key),
            google_password = COALESCE(excluded.google_password, accounts.google_password),
            session_file    = COALESCE(excluded.session_file, accounts.session_file),
            active          = excluded.active,
            needs_reauth    = excluded.needs_reauth
        """,
        (email, display_name, api_key, google_password,
         session_file, int(active), int(needs_reauth)),
    )


def get_account(conn: sqlite3.Connection, email: str) -> Optional[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM accounts WHERE email = ?", (email,)
    ).fetchone()


def list_accounts(conn: sqlite3.Connection) -> list:
    return conn.execute("SELECT * FROM accounts ORDER BY email").fetchall()


def update_account_api_key(conn: sqlite3.Connection, email: str, api_key: str) -> None:
    conn.execute(
        "UPDATE accounts SET api_key = ?, last_key_generated_at = ? WHERE email = ?",
        (api_key, _now_iso(), email),
    )


# ---------------------------------------------------------------------------
# Sync state helpers
# ---------------------------------------------------------------------------

def get_last_synced_at(conn: sqlite3.Connection, email: str) -> Optional[str]:
    row = conn.execute(
        "SELECT last_synced_at FROM sync_state WHERE account_email = ?", (email,)
    ).fetchone()
    return row["last_synced_at"] if row else None


def set_last_synced_at(conn: sqlite3.Connection, email: str, ts: Optional[str]) -> None:
    conn.execute(
        """
        INSERT INTO sync_state (account_email, last_synced_at) VALUES (?, ?)
        ON CONFLICT(account_email) DO UPDATE SET last_synced_at = excluded.last_synced_at
        """,
        (email, ts),
    )


# ---------------------------------------------------------------------------
# Meeting helpers
# ---------------------------------------------------------------------------

_MEETING_DEFAULTS: dict = {
    "title": None, "started_at": None, "duration_seconds": None,
    "member_email": None, "member_name": None, "fathom_url": None,
    "raw_json": None, "transcript_json": None, "summary_json": None,
    "synced_at": None,
    # legacy columns still accepted from sync.py
    "account_email": None, "summary_text": None,
}


def upsert_meeting(conn: sqlite3.Connection, call_id: str, data: dict) -> None:
    """Insert or update a meeting row."""
    now = _now_iso()
    full_data = {**_MEETING_DEFAULTS, **data}
    if not full_data.get("synced_at"):
        full_data["synced_at"] = now
    conn.execute(
        """
        INSERT INTO meetings (
            call_id, title, started_at, duration_seconds,
            member_email, member_name, fathom_url,
            raw_json, transcript_json, summary_json, synced_at,
            account_email, summary_text
        ) VALUES (
            :call_id, :title, :started_at, :duration_seconds,
            :member_email, :member_name, :fathom_url,
            :raw_json, :transcript_json, :summary_json, :synced_at,
            :account_email, :summary_text
        )
        ON CONFLICT(call_id) DO UPDATE SET
            title           = excluded.title,
            started_at      = COALESCE(excluded.started_at, meetings.started_at),
            duration_seconds = COALESCE(excluded.duration_seconds, meetings.duration_seconds),
            member_email    = COALESCE(excluded.member_email, meetings.member_email),
            member_name     = COALESCE(excluded.member_name, meetings.member_name),
            fathom_url      = COALESCE(excluded.fathom_url, meetings.fathom_url),
            raw_json        = COALESCE(excluded.raw_json, meetings.raw_json),
            transcript_json = COALESCE(excluded.transcript_json, meetings.transcript_json),
            summary_json    = COALESCE(excluded.summary_json, meetings.summary_json),
            synced_at       = excluded.synced_at,
            account_email   = COALESCE(excluded.account_email, meetings.account_email),
            summary_text    = COALESCE(excluded.summary_text, meetings.summary_text)
        """,
        {**full_data, "call_id": call_id},
    )


def set_folder_path(conn: sqlite3.Connection, call_id: str, folder_path: str) -> None:
    conn.execute(
        "UPDATE meetings SET folder_path = ? WHERE call_id = ?",
        (folder_path, call_id),
    )


def set_video_path(conn: sqlite3.Connection, call_id: str, video_path: str) -> None:
    """Record that a video file has been downloaded to video_path."""
    conn.execute(
        """
        UPDATE meetings SET
            video_path = ?,
            has_video = 1,
            video_downloaded_at = ?
        WHERE call_id = ?
        """,
        (video_path, _now_iso(), call_id),
    )


def set_meeting_accessible(conn: sqlite3.Connection, call_id: str, accessible: bool) -> None:
    """Mark a meeting as inaccessible (departed user, revoked access)."""
    conn.execute(
        "UPDATE meetings SET accessible = ? WHERE call_id = ?",
        (1 if accessible else 0, call_id),
    )


def set_matched(conn: sqlite3.Connection, call_id: str, method: str) -> None:
    """Record that a video file was matched to this meeting via matcher.py."""
    conn.execute(
        "UPDATE meetings SET match_method = ?, matched_at = ? WHERE call_id = ?",
        (method, _now_iso(), call_id),
    )


def get_meeting(conn: sqlite3.Connection, call_id: str) -> Optional[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM meetings WHERE call_id = ?", (call_id,)
    ).fetchone()


def get_meetings_missing_video(
    conn: sqlite3.Connection, member_email: Optional[str] = None
) -> list:
    """Return meetings that need video download (has_video=0, accessible=1, folder assigned)."""
    query = """
        SELECT call_id, title, started_at, member_email, folder_path
        FROM meetings
        WHERE has_video = 0
          AND accessible = 1
          AND folder_path IS NOT NULL
    """
    params = []
    if member_email:
        query += " AND member_email = ?"
        params.append(member_email)
    return conn.execute(query, params).fetchall()


# Keep old name as alias for any existing callers
def get_meetings_without_video(
    conn: sqlite3.Connection, account_email: Optional[str] = None
) -> list:
    return get_meetings_missing_video(conn, member_email=account_email)


def get_meetings_without_folder(
    conn: sqlite3.Connection, account_email: Optional[str] = None
) -> list:
    if account_email:
        return conn.execute(
            "SELECT * FROM meetings WHERE folder_path IS NULL AND account_email = ? ORDER BY recording_start DESC",
            (account_email,),
        ).fetchall()
    return conn.execute(
        "SELECT * FROM meetings WHERE folder_path IS NULL ORDER BY recording_start DESC"
    ).fetchall()


def get_meetings_for_neo4j(
    conn: sqlite3.Connection, incremental: bool = True
) -> list:
    """Return meetings with transcript_json for Neo4j ingestion.

    incremental=True  — only meetings not yet ingested (neo4j_ingested_at IS NULL)
    incremental=False — all meetings with a transcript (full re-ingest)
    """
    if incremental:
        return conn.execute(
            """
            SELECT * FROM meetings
            WHERE transcript_json IS NOT NULL
              AND neo4j_ingested_at IS NULL
            ORDER BY recording_start DESC
            """
        ).fetchall()
    return conn.execute(
        "SELECT * FROM meetings WHERE transcript_json IS NOT NULL ORDER BY recording_start DESC"
    ).fetchall()


def set_neo4j_ingested_at(conn: sqlite3.Connection, call_id: str) -> None:
    """Mark a meeting as ingested into Neo4j."""
    conn.execute(
        "UPDATE meetings SET neo4j_ingested_at = ? WHERE call_id = ?",
        (_now_iso(), call_id),
    )


def get_neo4j_stats(conn: sqlite3.Connection) -> dict:
    """Return counts for Neo4j ingestion status dashboard."""
    total = conn.execute(
        "SELECT COUNT(*) FROM meetings WHERE transcript_json IS NOT NULL"
    ).fetchone()[0]
    ingested = conn.execute(
        "SELECT COUNT(*) FROM meetings WHERE transcript_json IS NOT NULL AND neo4j_ingested_at IS NOT NULL"
    ).fetchone()[0]
    last_row = conn.execute(
        "SELECT neo4j_ingested_at FROM meetings WHERE neo4j_ingested_at IS NOT NULL ORDER BY neo4j_ingested_at DESC LIMIT 1"
    ).fetchone()
    return {
        "total_with_transcript": total,
        "ingested": ingested,
        "pending": total - ingested,
        "last_ingested_at": last_row[0] if last_row else None,
    }


def count_meetings(conn: sqlite3.Connection, account_email: Optional[str] = None) -> int:
    if account_email:
        row = conn.execute(
            "SELECT COUNT(*) FROM meetings WHERE account_email = ?", (account_email,)
        ).fetchone()
    else:
        row = conn.execute("SELECT COUNT(*) FROM meetings").fetchone()
    return row[0] if row else 0


# ---------------------------------------------------------------------------
# Attendee helpers
# ---------------------------------------------------------------------------

def upsert_attendee(
    conn: sqlite3.Connection,
    call_id: str,
    name: Optional[str],
    email: Optional[str],
) -> None:
    if not name and not email:
        return
    # Use email if available, otherwise use a synthetic key based on name
    dedup_email = email if email else f"__name__{name}"
    conn.execute(
        """
        INSERT INTO attendees (call_id, name, email)
        VALUES (?, ?, ?)
        ON CONFLICT(call_id, email) DO UPDATE SET name = excluded.name
        """,
        (call_id, name, dedup_email),
    )


def get_attendees(conn: sqlite3.Connection, call_id: str) -> list:
    return conn.execute(
        "SELECT * FROM attendees WHERE call_id = ?", (call_id,)
    ).fetchall()


# ---------------------------------------------------------------------------
# Action item helpers
# ---------------------------------------------------------------------------

def upsert_action_item(conn: sqlite3.Connection, call_id: str, data: dict) -> None:
    now = _now_iso()
    conn.execute(
        """
        INSERT INTO action_items (
            call_id, description, assignee_name, assignee_email,
            completed, user_generated, recording_timestamp, playback_url, created_at, updated_at
        ) VALUES (
            :call_id, :description, :assignee_name, :assignee_email,
            :completed, :user_generated, :recording_timestamp, :playback_url, :now, :now
        )
        ON CONFLICT(call_id, description) DO UPDATE SET
            completed      = excluded.completed,
            user_generated = excluded.user_generated,
            updated_at     = :now
        """,
        {**data, "call_id": call_id, "now": now, "user_generated": data.get("user_generated", 0)},
    )


def get_action_items(conn: sqlite3.Connection, call_id: str) -> list:
    return conn.execute(
        "SELECT * FROM action_items WHERE call_id = ?", (call_id,)
    ).fetchall()


# ---------------------------------------------------------------------------
# Sync run helpers
# ---------------------------------------------------------------------------

def start_sync_run(conn: sqlite3.Connection, total_accounts: int) -> int:
    now = _now_iso()
    cur = conn.execute(
        "INSERT INTO sync_runs (started_at, status, total_accounts) VALUES (?, 'running', ?)",
        (now, total_accounts),
    )
    conn.commit()
    return cur.lastrowid


def finish_sync_run(
    conn: sqlite3.Connection,
    run_id: int,
    status: str,
    total_meetings: int,
    total_errors: int,
    report_path: Optional[str] = None,
    notes: Optional[str] = None,
    accounts_success: int = 0,
    accounts_partial: int = 0,
    accounts_failed: int = 0,
    meetings_new: int = 0,
    videos_downloaded: int = 0,
    duration_seconds: Optional[int] = None,
) -> None:
    conn.execute(
        """
        UPDATE sync_runs SET
            completed_at      = ?,
            status            = ?,
            total_meetings    = ?,
            total_errors      = ?,
            accounts_success  = ?,
            accounts_partial  = ?,
            accounts_failed   = ?,
            meetings_new      = ?,
            videos_downloaded = ?,
            duration_seconds  = COALESCE(?, duration_seconds),
            report_path       = COALESCE(?, report_path),
            notes             = COALESCE(?, notes)
        WHERE id = ?
        """,
        (
            _now_iso(), status, total_meetings, total_errors,
            accounts_success, accounts_partial, accounts_failed,
            meetings_new, videos_downloaded, duration_seconds,
            report_path, notes, run_id,
        ),
    )


def start_run_account(
    conn: sqlite3.Connection, run_id: int, account_email: str
) -> int:
    cur = conn.execute(
        "INSERT INTO sync_run_accounts (run_id, account_email, status, started_at) VALUES (?, ?, 'running', ?)",
        (run_id, account_email, _now_iso()),
    )
    conn.commit()
    return cur.lastrowid


def finish_run_account(
    conn: sqlite3.Connection,
    row_id: int,
    status: str,
    meetings_processed: int = 0,
    meetings_new: int = 0,
    meetings_inaccessible: int = 0,
    videos_downloaded: int = 0,
    action_required: Optional[str] = None,
) -> None:
    conn.execute(
        """
        UPDATE sync_run_accounts SET
            status                = ?,
            meetings_processed    = ?,
            meetings_new          = ?,
            meetings_inaccessible = ?,
            videos_downloaded     = ?,
            action_required       = COALESCE(?, action_required),
            completed_at          = ?
        WHERE id = ?
        """,
        (
            status, meetings_processed, meetings_new,
            meetings_inaccessible, videos_downloaded,
            action_required, _now_iso(), row_id,
        ),
    )


def get_sync_runs(conn: sqlite3.Connection, limit: int = 20) -> list:
    return conn.execute(
        "SELECT * FROM sync_runs ORDER BY started_at DESC LIMIT ?", (limit,)
    ).fetchall()


def get_failures(conn: sqlite3.Connection, run_id: Optional[int] = None) -> list:
    if run_id:
        return conn.execute(
            """SELECT * FROM sync_run_accounts
               WHERE run_id = ? AND status LIKE 'FAILED%'""",
            (run_id,),
        ).fetchall()
    return conn.execute(
        "SELECT * FROM sync_run_accounts WHERE status LIKE 'FAILED%' ORDER BY started_at DESC"
    ).fetchall()
