"""
Core sync logic for fathom-sync.

Fetches meetings from the Fathom SDK and writes them to SQLite.
Supports multiple accounts and incremental sync via last_synced_at.
"""

import json
import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from fathom_python import Fathom
from fathom_python.models import security

from config import Account, get_lookback_days, get_nas_mount
from db import (
    get_conn,
    get_last_synced_at,
    set_folder_path,
    set_last_synced_at,
    set_meeting_accessible,
    upsert_account,
    upsert_action_item,
    upsert_attendee,
    upsert_meeting,
)
from file_structure import ensure_folder, sidecar_paths

logger = logging.getLogger(__name__)


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _to_utc_aware(dt: Any) -> Optional[datetime]:
    """Coerce a datetime (aware or naive) or ISO string to UTC-aware."""
    if dt is None:
        return None
    if isinstance(dt, str):
        dt = datetime.fromisoformat(dt.replace("Z", "+00:00"))
    if isinstance(dt, datetime):
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt
    return None


def _ts_to_seconds(ts) -> Optional[int]:
    """Convert a timestamp to integer seconds. Accepts int/float or HH:MM:SS string."""
    if ts is None:
        return None
    if isinstance(ts, (int, float)):
        return int(ts)
    if isinstance(ts, str):
        try:
            parts = ts.split(":")
            if len(parts) == 3:
                return int(parts[0]) * 3600 + int(parts[1]) * 60 + int(float(parts[2]))
            if len(parts) == 2:
                return int(parts[0]) * 60 + int(float(parts[1]))
        except (ValueError, AttributeError):
            pass
    return None


def _extract_transcript_json(transcript_items: List[Any]) -> Optional[str]:
    """Serialize SDK transcript objects to a JSON array of segments (spec format)."""
    if not transcript_items:
        return None
    segments = []
    for item in transcript_items:
        # speaker_name may be a TranscriptItemSpeaker object with a display_name field
        speaker_raw = getattr(item, "speaker_name", None) or getattr(item, "speaker", None)
        if hasattr(speaker_raw, "display_name"):
            speaker = speaker_raw.display_name or "Unknown"
        else:
            speaker = str(speaker_raw) if speaker_raw else "Unknown"
        start_s = (_ts_to_seconds(getattr(item, "start_time", None))
                   or _ts_to_seconds(getattr(item, "timestamp", None)))
        end_s = _ts_to_seconds(getattr(item, "end_time", None))
        text = getattr(item, "text", None) or ""
        if text:
            segments.append({
                "speaker": speaker,
                "start_seconds": start_s,
                "end_seconds": end_s,
                "text": text,
            })
    return json.dumps(segments) if segments else None


def _transcript_json_to_text(transcript_json: Optional[str]) -> str:
    """Convert transcript JSON to plain readable text (for logging/debug)."""
    if not transcript_json:
        return ""
    try:
        segments = json.loads(transcript_json)
    except (ValueError, TypeError):
        return ""
    lines = []
    for seg in segments:
        speaker = seg.get("speaker", "Unknown")
        text = seg.get("text", "")
        start_s = seg.get("start_seconds")
        if text:
            prefix = f"[{start_s}s] " if start_s is not None else ""
            lines.append(f"{prefix}{speaker}: {text}")
    return "\n\n".join(lines)


def _write_sidecars(folder: Path, meeting_row: dict, transcript_json: Optional[str],
                    summary_json: Optional[str], metadata: dict) -> None:
    """Write sidecar files: transcript.json, summary.json, metadata.json."""
    ensure_folder(folder)
    paths = sidecar_paths(folder)

    if transcript_json:
        try:
            parsed = json.loads(transcript_json)
        except (ValueError, TypeError):
            parsed = transcript_json
        with open(paths["transcript_json"], "w", encoding="utf-8") as f:
            json.dump(parsed, f, indent=2, ensure_ascii=False)

    if summary_json:
        try:
            parsed_sum = json.loads(summary_json)
        except (ValueError, TypeError):
            parsed_sum = summary_json
        with open(paths["summary_json"], "w", encoding="utf-8") as f:
            json.dump(parsed_sum, f, indent=2, ensure_ascii=False)

    with open(paths["metadata_json"], "w", encoding="utf-8") as f:
        json.dump(metadata, f, indent=2, default=str, ensure_ascii=False)


def ingest_webhook_payload(
    payload: dict,
    account_email: str,
    db_path: str,
    nas_base: str = "",
) -> dict:
    """
    Ingest a Fathom webhook payload into SQLite and write NAS sidecar files.

    This is the real-time ingestion path triggered by webhook_listener.py.
    Uses the same upsert helpers as the SDK sync path so duplicates are
    handled idempotently.

    Parameters
    ----------
    payload:
        Decoded JSON body of the Fathom webhook POST.
    account_email:
        Email of the account that registered the webhook (used as fallback
        if recorded_by.email is absent and for DB account_email column).
    db_path:
        SQLite database path.
    nas_base:
        NAS root path for folder creation and sidecar writing.

    Returns
    -------
    dict with keys: transcript_segments, action_items, attendees
    """
    call_id = str(payload.get("recording_id", ""))
    if not call_id or call_id == "0":
        raise ValueError("Webhook payload missing recording_id")

    title = payload.get("title") or f"Meeting {call_id}"
    recorded_by = payload.get("recorded_by") or {}
    member_email = recorded_by.get("email") or account_email
    member_name = recorded_by.get("name")
    fathom_url = payload.get("url") or f"https://fathom.video/calls/{call_id}"

    rec_start = payload.get("recording_start_time") or payload.get("created_at")
    rec_end = payload.get("recording_end_time")
    started_at = _to_utc_aware(rec_start).isoformat() if rec_start else None
    duration_seconds = None
    if rec_start and rec_end:
        try:
            s = _to_utc_aware(rec_start)
            e = _to_utc_aware(rec_end)
            if s and e:
                duration_seconds = max(0, round((e - s).total_seconds()))
        except Exception:
            pass

    # Transcript — webhook uses HH:MM:SS timestamps (handled by _ts_to_seconds)
    transcript_segments = []
    for seg in (payload.get("transcript") or []):
        speaker_obj = seg.get("speaker") or {}
        speaker = speaker_obj.get("display_name") if isinstance(speaker_obj, dict) else str(speaker_obj)
        speaker = speaker or "Unknown"
        start_s = _ts_to_seconds(seg.get("timestamp") or seg.get("start_time") or "")
        text = seg.get("text") or ""
        if text:
            transcript_segments.append({
                "speaker": speaker,
                "start_seconds": start_s,
                "end_seconds": None,
                "text": text,
            })
    transcript_json = json.dumps(transcript_segments) if transcript_segments else None

    # Action items
    action_items_data = []
    for item in (payload.get("action_items") or []):
        desc = item.get("description")
        if not desc:
            continue
        assignee = item.get("assignee") or {}
        action_items_data.append({
            "description": desc,
            "assignee_name": assignee.get("name"),
            "assignee_email": assignee.get("email"),
            "completed": bool(item.get("completed", False)),
            "user_generated": bool(item.get("user_generated", False)),
            "recording_timestamp": item.get("recording_timestamp") or "",
            "playback_url": item.get("recording_playback_url"),
        })

    # Summary
    summaries = []
    ds = payload.get("default_summary")
    if ds and isinstance(ds, dict):
        markdown = ds.get("markdown_formatted")
        template = ds.get("template_name") or "overview"
        if markdown:
            summaries.append({"type": template, "content": markdown})

    summary_json = json.dumps({
        "call_id": call_id,
        "summaries": summaries,
        "action_items": action_items_data,
    }) if (summaries or action_items_data) else None

    raw_json = json.dumps(payload, default=str)

    meeting_data = {
        "account_email": account_email,
        "title": title,
        "started_at": started_at,
        "duration_seconds": duration_seconds,
        "member_name": member_name,
        "member_email": member_email,
        "fathom_url": fathom_url,
        "transcript_json": transcript_json,
        "summary_json": summary_json,
        "raw_json": raw_json,
    }

    with get_conn(db_path) as conn:
        upsert_meeting(conn, call_id, meeting_data)

        for inv in (payload.get("calendar_invitees") or []):
            upsert_attendee(conn, call_id, name=inv.get("name"), email=inv.get("email"))

        for item_data in action_items_data:
            upsert_action_item(conn, call_id, {
                **item_data,
                "completed": int(item_data["completed"]),
                "user_generated": int(item_data["user_generated"]),
            })

        if nas_base and member_name and started_at:
            try:
                from file_structure import meeting_path as _meeting_path
                folder = _meeting_path(
                    nas_root=nas_base,
                    member_name=member_name,
                    started_at=started_at,
                    call_id=call_id,
                    title=title,
                )
                metadata = {
                    "call_id": call_id,
                    "title": title,
                    "started_at": started_at,
                    "duration_seconds": duration_seconds,
                    "member_email": member_email,
                    "member_name": member_name,
                    "fathom_url": fathom_url,
                    "share_url": payload.get("share_url"),
                    "synced_at": _now_utc().isoformat(),
                }
                _write_sidecars(folder, meeting_data, transcript_json, summary_json, metadata)
                set_folder_path(conn, call_id, str(folder))
            except Exception as exc:
                logger.warning("NAS folder/sidecar write failed for %s: %s", call_id, exc)

    return {
        "transcript_segments": len(transcript_segments),
        "action_items": len(action_items_data),
        "attendees": len(payload.get("calendar_invitees") or []),
    }


def sync_account(account: Account, db_path: str, max_meetings: Optional[int] = None) -> dict:
    """
    Sync all meetings for a single Fathom account.

    Returns a summary dict with counts and status.
    """
    print(f"\nSyncing account: {account.display_name} ({account.email})")

    if not account.api_key:
        logger.warning("No API key for %s — skipping", account.email)
        return {
            "account": account.email,
            "status": "skipped",
            "imported": 0,
            "skipped": 1,
            "errors": 0,
        }

    # Ensure account row exists in DB
    with get_conn(db_path) as conn:
        upsert_account(conn, account.email, account.display_name, api_key=account.api_key)
        last_synced_at_str = get_last_synced_at(conn, account.email)

    # Determine start date
    if last_synced_at_str:
        try:
            last_sync = _to_utc_aware(last_synced_at_str)
            start = last_sync - timedelta(hours=1)
            print(f"  Incremental sync from {start.isoformat()}")
        except (ValueError, TypeError) as e:
            logger.warning("Could not parse last_synced_at, falling back to full sync: %s", e)
            start = _now_utc() - timedelta(days=get_lookback_days())
            print(f"  Full sync (last {get_lookback_days()} days)")
    else:
        start = _now_utc() - timedelta(days=get_lookback_days())
        print(f"  First sync: fetching last {get_lookback_days()} days")

    end = _now_utc()

    # Initialize Fathom SDK client
    sec = security.Security(api_key_auth=account.api_key)
    client = Fathom(security=sec)

    # Fetch all meetings with pagination
    all_meetings = []
    cursor = None
    page = 1

    while True:
        params: dict = {
            "include_transcript": True,
            "include_summary": True,
            "include_action_items": True,
            "created_after": start.isoformat(),
        }
        if cursor:
            params["cursor"] = cursor

        try:
            response = client.list_meetings(**params)
            meetings = (
                response.result.items
                if response and hasattr(response.result, "items")
                else []
            )

            for m in meetings:
                meeting_time = (
                    getattr(m, "recording_start_time", None)
                    or getattr(m, "scheduled_start_time", None)
                )
                if meeting_time:
                    mt_utc = _to_utc_aware(meeting_time)
                    if mt_utc and mt_utc <= end:
                        all_meetings.append(m)
                else:
                    all_meetings.append(m)
                if max_meetings and len(all_meetings) >= max_meetings:
                    break

            print(f"  Page {page}: {len(meetings)} meetings")

            if max_meetings and len(all_meetings) >= max_meetings:
                break
            cursor = (
                response.result.next_cursor
                if response and hasattr(response.result, "next_cursor")
                else None
            )
            if not cursor:
                break
            page += 1

        except Exception as e:
            logger.error("Failed to fetch meetings page %d: %s", page, e)
            if all_meetings:
                print(f"  Partial fetch: {len(all_meetings)} meetings before error")
                break
            return {
                "account": account.email,
                "status": "error",
                "error": str(e),
                "imported": 0,
                "skipped": 0,
                "errors": 1,
                "error_messages": [str(e)],
            }

    print(f"  Total retrieved: {len(all_meetings)}")

    if not all_meetings:
        print("  Nothing to import.")
        with get_conn(db_path) as conn:
            set_last_synced_at(conn, account.email, end.isoformat())
        return {"account": account.email, "status": "success", "imported": 0, "skipped": 0, "errors": 0}

    # Write to SQLite
    imported = 0
    inaccessible = 0
    errors = 0
    error_messages = []
    nas_base = get_nas_mount()

    with get_conn(db_path) as conn:
        for meeting in all_meetings:
            try:
                accessible = _import_meeting(conn, meeting, account.email, client, nas_base)
                if accessible is False:
                    inaccessible += 1
                else:
                    imported += 1
            except Exception as e:
                cid = getattr(meeting, "recording_id", "unknown")
                logger.error("Failed to import meeting %s: %s", cid, e)
                error_messages.append(f"meeting {cid}: {e}")
                errors += 1

        set_last_synced_at(conn, account.email, end.isoformat())

    print(f"  Imported: {imported}  Inaccessible: {inaccessible}  Errors: {errors}")
    return {
        "account": account.email,
        "status": "success" if errors == 0 else "partial",
        "imported": imported,
        "inaccessible": inaccessible,
        "skipped": 0,
        "errors": errors,
        "error_messages": error_messages,
    }


def _import_meeting(
    conn,
    meeting: Any,
    account_email: str,
    client: Fathom,
    nas_base: str,
) -> bool:
    """Write one meeting (and its attendees/action items) to SQLite, create NAS folder + sidecars.

    Returns False if the meeting was marked inaccessible, True otherwise.
    """
    raw_id = getattr(meeting, "recording_id", None)
    if not raw_id:
        raise ValueError(f"meeting has no recording_id — cannot import: {meeting}")
    call_id = str(raw_id)

    # Title
    title = getattr(meeting, "title", None) or f"Meeting {call_id}"
    meeting_title = getattr(meeting, "meeting_title", None) or title

    # Timestamps
    rec_start = getattr(meeting, "recording_start_time", None)
    rec_end = getattr(meeting, "recording_end_time", None)
    sched_start = getattr(meeting, "scheduled_start_time", None)
    sched_end = getattr(meeting, "scheduled_end_time", None)

    duration_seconds = None
    if rec_start and rec_end:
        try:
            s = _to_utc_aware(rec_start)
            e = _to_utc_aware(rec_end)
            if s and e:
                duration_seconds = round((e - s).total_seconds())
        except Exception:
            pass

    # Member (recorded-by)
    recorded_by = getattr(meeting, "recorded_by", None)
    member_email = getattr(recorded_by, "email", None) if recorded_by else None
    member_name = getattr(recorded_by, "name", None) if recorded_by else None

    # External attendees flag
    domains_type = getattr(meeting, "calendar_invitees_domains_type", None)
    has_external = domains_type == "one_or_more_external"

    # Transcript as structured JSON (from inline list_meetings response — no secondary call)
    transcript_json = _extract_transcript_json(getattr(meeting, "transcript", None) or [])

    # Collect action items early so they can be included in summary_json
    action_items_data = []
    for item in (getattr(meeting, "action_items", None) or []):
        description = getattr(item, "description", None)
        if not description:
            continue
        assignee = getattr(item, "assignee", None)
        action_items_data.append({
            "description": description,
            "assignee_name": getattr(assignee, "name", None) if assignee else None,
            "assignee_email": getattr(assignee, "email", None) if assignee else None,
            "completed": bool(getattr(item, "completed", False)),
            "user_generated": bool(getattr(item, "user_generated", False)),
            "recording_timestamp": str(getattr(item, "recording_timestamp", "") or ""),
            "playback_url": getattr(item, "recording_playback_url", None),
        })

    # Inline summary from list_meetings response (no secondary call)
    summaries = []
    default_summary = getattr(meeting, "default_summary", None)
    if default_summary:
        markdown = getattr(default_summary, "markdown_formatted", None)
        template = getattr(default_summary, "template_name", None) or "overview"
        if markdown:
            summaries.append({"type": template, "content": markdown})

    summary_json = json.dumps({
        "call_id": call_id,
        "summaries": summaries,
        "action_items": action_items_data,
    }) if (summaries or action_items_data) else None

    # Build raw JSON snapshot (PERMANENT — never remove)
    raw_json = json.dumps({
        "call_id": call_id,
        "title": title,
        "meeting_title": meeting_title,
        "url": getattr(meeting, "url", None),
        "share_url": getattr(meeting, "share_url", None),
        "scheduled_start": sched_start.isoformat() if sched_start else None,
        "scheduled_end": sched_end.isoformat() if sched_end else None,
        "recording_start": rec_start.isoformat() if rec_start else None,
        "recording_end": rec_end.isoformat() if rec_end else None,
        "transcript_language": getattr(meeting, "transcript_language", None),
        "recorded_by": {"name": member_name, "email": member_email} if recorded_by else None,
        "calendar_invitees": [
            {
                "name": getattr(inv, "name", None),
                "email": getattr(inv, "email", None),
                "is_external": getattr(inv, "is_external", False),
            }
            for inv in (getattr(meeting, "calendar_invitees", None) or [])
        ],
    }, default=str)

    started_at = rec_start.isoformat() if rec_start else None
    # Use the URL from the API response (browser-facing URL, differs from recording_id)
    fathom_url = getattr(meeting, "url", None) or f"https://fathom.video/calls/{call_id}"

    meeting_data = {
        "account_email": account_email,
        "title": title,
        "started_at": started_at,
        "duration_seconds": duration_seconds,
        "member_name": member_name,
        "member_email": member_email,
        "fathom_url": fathom_url,
        "transcript_json": transcript_json,
        "summary_json": summary_json,
        "raw_json": raw_json,
    }

    # Upsert the meeting row first so the record exists before any secondary API calls.
    # This ensures set_meeting_accessible() works correctly even for brand-new meetings.
    upsert_meeting(conn, call_id, meeting_data)

    # Secondary summary fetch — only needed when the inline response had no summary.
    # A 403/404 here means the account has lost access to this meeting; mark it inaccessible.
    if not summaries:
        try:
            sum_resp = client.get_recording_summary(recording_id=call_id)
            if sum_resp and hasattr(sum_resp, "summary") and sum_resp.summary:
                markdown = getattr(sum_resp.summary, "markdown_formatted", None)
                template = getattr(sum_resp.summary, "template_name", None) or "overview"
                if markdown:
                    new_summary_json = json.dumps({
                        "call_id": call_id,
                        "summaries": [{"type": template, "content": markdown}],
                        "action_items": action_items_data,
                    })
                    conn.execute(
                        "UPDATE meetings SET summary_json = ? WHERE call_id = ?",
                        (new_summary_json, call_id),
                    )
                    summary_json = new_summary_json
        except Exception as e:
            status_code = getattr(e, "status_code", None) or getattr(e, "status", None)
            if status_code in (403, 404):
                logger.warning("Meeting %s inaccessible (HTTP %s) — marking accessible=0", call_id, status_code)
                set_meeting_accessible(conn, call_id, False)
                return False
            logger.debug("Summary fetch skipped for %s: %s", call_id, e)

    # Create NAS folder and write sidecars if NAS is configured
    if nas_base and member_name:
        try:
            from file_structure import meeting_path as _meeting_path
            folder = _meeting_path(
                nas_root=nas_base,
                member_name=member_name,
                started_at=started_at,
                call_id=call_id,
                title=title,
            )
            metadata = {
                "call_id": call_id,
                "title": title,
                "started_at": started_at,
                "duration_seconds": duration_seconds,
                "member_email": member_email,
                "member_name": member_name,
                "fathom_url": fathom_url,
                "share_url": getattr(meeting, "share_url", None),
                "synced_at": _now_utc().isoformat(),
            }
            _write_sidecars(folder, meeting_data, transcript_json, summary_json, metadata)
            set_folder_path(conn, call_id, str(folder))
        except Exception as e:
            logger.warning("NAS folder/sidecar write failed for %s: %s", call_id, e)

    # Attendees
    for inv in (getattr(meeting, "calendar_invitees", None) or []):
        upsert_attendee(
            conn,
            call_id,
            name=getattr(inv, "name", None),
            email=getattr(inv, "email", None),
        )

    # Action items (reuse pre-collected data)
    for item_data in action_items_data:
        upsert_action_item(conn, call_id, {
            **item_data,
            "completed": int(item_data["completed"]),
            "user_generated": int(item_data["user_generated"]),
        })

    return True
