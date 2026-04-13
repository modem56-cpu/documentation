"""
File structure utilities for fathom-sync.

Canonical NAS layout:
  {NAS_ROOT}/{MemberName}/{YYYY-MM}/{YYYY-MM-DD} - {call_id} - {Sanitized Title}/
    video.mp4
    transcript.json
    summary.json
    metadata.json

Reserved top-level folders:
  _unmatched/    Videos from migration that could not be matched
  _db_backup/    SQLite DB backups
"""

import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional


def sanitize_title(title: str, max_length: int = 80) -> str:
    """
    Convert a meeting title to a filesystem-safe folder name.

    Rules (per spec 002):
    1. Strip leading/trailing whitespace
    2. Replace / \\ : * ? " < > | with -
    3. Collapse \\s*-\\s* to ' - '
    4. Collapse multiple consecutive hyphens
    5. Collapse multiple spaces
    6. Truncate to max_length
    7. Strip trailing periods or spaces
    """
    if not title:
        return "untitled"
    s = title.strip()
    s = re.sub(r'[/\\:*?"<>|]', '-', s)
    s = re.sub(r'\s*-\s*', ' - ', s)
    s = re.sub(r'-{2,}', '-', s)
    s = re.sub(r' {2,}', ' ', s)
    s = s[:max_length].rstrip('. ')
    return s or "untitled"


def meeting_folder_name(call_id: str, started_at: Optional[str], title: str) -> str:
    """
    Build the leaf folder name: 'YYYY-MM-DD - {call_id} - {sanitized_title}'.

    started_at should be an ISO 8601 string (UTC).
    Falls back to 'undated' if started_at is None or unparseable.
    """
    date_prefix = "undated"
    if started_at:
        try:
            dt = datetime.fromisoformat(started_at.replace("Z", "+00:00"))
            date_prefix = dt.strftime("%Y-%m-%d")
        except (ValueError, TypeError):
            pass
    safe = sanitize_title(title)
    return f"{date_prefix} - {call_id} - {safe}"


def meeting_month_folder(started_at: Optional[str]) -> str:
    """Return the YYYY-MM month folder name."""
    if started_at:
        try:
            dt = datetime.fromisoformat(started_at.replace("Z", "+00:00"))
            return dt.strftime("%Y-%m")
        except (ValueError, TypeError):
            pass
    return "undated"


def meeting_path(
    nas_root: str,
    member_name: str,
    started_at: Optional[str],
    call_id: str,
    title: str,
) -> Path:
    """
    Return the full NAS path for a meeting folder.

    Structure: {nas_root}/{member_name}/{YYYY-MM}/{YYYY-MM-DD} - {call_id} - {title}/
    """
    if not nas_root:
        raise ValueError(
            "NAS root path not set. "
            "Provide nas_root argument or set FATHOM_NAS_MOUNT environment variable."
        )
    month = meeting_month_folder(started_at)
    folder = meeting_folder_name(call_id, started_at, title)
    return Path(nas_root) / member_name / month / folder


def sidecar_paths(folder: Path) -> dict:
    """
    Return expected sidecar file paths within a meeting folder.

    Keys: 'transcript_json', 'summary_json', 'metadata_json'
    """
    return {
        "transcript_json": folder / "transcript.json",
        "summary_json": folder / "summary.json",
        "metadata_json": folder / "metadata.json",
    }


def video_path(folder: Path) -> Path:
    """Return the expected video file path within a meeting folder."""
    return folder / "video.mp4"


def ensure_folder(path: Path) -> None:
    """Create folder and all parents. No-op if it already exists."""
    path.mkdir(parents=True, exist_ok=True)
