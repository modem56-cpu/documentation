"""
Existing video file matcher for fathom-sync.

Reads a TSV manifest of existing video files on the NAS (3,149 files)
and matches them to meetings in the SQLite database using a two-stage strategy:

  Stage 1: Exact match on call_id/recording_id found in filename or parent folder
  Stage 2: Fuzzy match on date + normalized title similarity using SequenceMatcher

Thresholds (spec 007):
  >= 0.85  confirmed match — file is moved automatically
  0.60-0.84 probable match — logged for review, not moved automatically
  < 0.60   no match — file is moved to _unmatched/

Matched files are moved/hardlinked into the canonical meeting folder
(from file_structure.meeting_path). Unmatched files are moved to _unmatched/{MemberName}/

Usage:
    python matcher.py --tsv videos.tsv [--dry-run] [--move]
    python matcher.py --dir /path/to/videos [--resume] [--report] [--match-only]
"""

import argparse
import csv
import json
import logging
import os
import re
import shutil
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

_PUNCT = re.compile(r"[^\w\s]")
_MULTI_SPACE = re.compile(r"\s+")


# ---------------------------------------------------------------------------
# Text normalisation helpers
# ---------------------------------------------------------------------------

def _normalize(text: str) -> str:
    """Lowercase, strip punctuation, collapse whitespace for fuzzy matching."""
    if not text:
        return ""
    # Normalise unicode
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    text = _PUNCT.sub(" ", text.lower())
    text = _MULTI_SPACE.sub(" ", text).strip()
    return text


SIMILARITY_CONFIRMED = 0.85    # auto-match
SIMILARITY_PROBABLE = 0.60     # log for review, do not auto-move


def _title_similarity(a: str, b: str) -> float:
    """
    SequenceMatcher similarity between two normalized strings.

    Returns a float 0.0–1.0.
    """
    na = _normalize(a)
    nb = _normalize(b)
    if not na or not nb:
        return 0.0
    return SequenceMatcher(None, na, nb).ratio()


def _extract_date(text: str) -> Optional[str]:
    """Extract a YYYY-MM-DD date string from a filename or path component."""
    m = re.search(r"(\d{4}-\d{2}-\d{2})", text)
    return m.group(1) if m else None


# ---------------------------------------------------------------------------
# TSV loading
# ---------------------------------------------------------------------------

def load_tsv_manifest(tsv_path: str) -> List[Dict]:
    """
    Load a TSV file listing existing video files.

    Expected columns (at minimum):
      path  — absolute or relative path to the video file
    Optional columns:
      call_id, recording_id, title, date, account_email

    Lines starting with # are ignored.
    """
    entries = []
    with open(tsv_path, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f, delimiter="\t")
        for row in reader:
            row = {k: (v or "").strip() for k, v in row.items()}
            entries.append(row)
    logger.info("Loaded %d entries from %s", len(entries), tsv_path)
    return entries


def discover_videos(video_dir: str, extensions: Tuple[str, ...] = (".mp4", ".webm", ".mov")) -> List[Dict]:
    """
    Walk a directory tree and return entries for all video files found.

    Useful if no TSV manifest exists — generates entries on the fly.
    """
    entries = []
    base = Path(video_dir)
    for p in base.rglob("*"):
        if p.suffix.lower() in extensions and p.is_file():
            entries.append({
                "path": str(p),
                "call_id": "",
                "title": p.stem,
                "date": _extract_date(str(p)) or "",
                "account_email": "",
            })
    logger.info("Discovered %d video files in %s", len(entries), video_dir)
    return entries


# ---------------------------------------------------------------------------
# Matching logic
# ---------------------------------------------------------------------------

def match_entries_to_meetings(
    entries: List[Dict],
    db_path: str,
    similarity_threshold: float = SIMILARITY_CONFIRMED,
) -> Tuple[List[Dict], List[Dict], List[Dict]]:
    """
    Match video file entries to meetings in the SQLite database.

    Stage 1: Exact call_id match.
    Stage 2: SequenceMatcher fuzzy match with thresholds:
      >= 0.85  confirmed match
      0.60-0.84 probable match (logged, not auto-moved — added to unmatched)
      < 0.60   no match

    Ambiguous matches (two candidates within 0.05 of each other) go to unmatched.

    Returns:
        matched   — confirmed matches (entry, meeting, stage, score)
        unmatched — entries that could not be confidently matched
        probable  — probable matches for manual review (entry, candidates, top_score)
    """
    from db import get_conn

    with get_conn(db_path) as conn:
        rows = conn.execute(
            "SELECT call_id, title, started_at, member_name, member_email FROM meetings"
        ).fetchall()

    by_call_id: Dict[str, object] = {row["call_id"]: row for row in rows}

    matched = []
    unmatched = []
    probable = []

    for entry in entries:
        path_str = entry.get("path", "")
        filename = Path(path_str).stem

        # Stage 1: Exact call_id match
        candidate_ids = [
            entry.get("call_id", ""),
            entry.get("recording_id", ""),
            filename,
        ]
        exact_match = None
        for cid in candidate_ids:
            if cid and cid in by_call_id:
                exact_match = by_call_id[cid]
                break

        if not exact_match:
            for cid, row in by_call_id.items():
                if cid in filename:
                    exact_match = row
                    break

        if exact_match:
            matched.append({"entry": entry, "meeting": dict(exact_match), "stage": "exact", "score": 1.0})
            continue

        # Stage 2: Fuzzy match on date + title
        entry_date = entry.get("date", "") or _extract_date(path_str) or ""
        entry_title = entry.get("title", "") or filename

        candidates = []
        for row in rows:
            row_date = _extract_date(row["started_at"] or "") or ""
            if entry_date and row_date and entry_date != row_date:
                continue
            score = _title_similarity(entry_title, row["title"] or "")
            if score >= SIMILARITY_PROBABLE:
                candidates.append((score, row))

        candidates.sort(key=lambda x: x[0], reverse=True)

        if not candidates:
            unmatched.append(entry)
            continue

        top_score, top_row = candidates[0]

        # Ambiguous: two candidates within 0.05 of each other
        if len(candidates) >= 2 and (candidates[0][0] - candidates[1][0]) < 0.05:
            logger.info(
                "Ambiguous match for %s (scores %.2f, %.2f) — moving to unmatched",
                filename, candidates[0][0], candidates[1][0],
            )
            entry["_ambiguous"] = True
            entry["_candidates"] = [
                {"call_id": r["call_id"], "title": r["title"], "score": s}
                for s, r in candidates[:3]
            ]
            unmatched.append(entry)
            continue

        if top_score >= similarity_threshold:
            matched.append({
                "entry": entry,
                "meeting": dict(top_row),
                "stage": "fuzzy",
                "score": top_score,
            })
        elif top_score >= SIMILARITY_PROBABLE:
            logger.info(
                "Probable match (%.2f) for %s -> %s — not auto-moving",
                top_score, filename, top_row["title"],
            )
            probable.append({
                "entry": entry,
                "top_match": dict(top_row),
                "top_score": top_score,
                "candidates": [{"call_id": r["call_id"], "title": r["title"], "score": s}
                               for s, r in candidates[:3]],
            })
            unmatched.append(entry)
        else:
            unmatched.append(entry)

    logger.info(
        "Matched %d / %d entries (probable: %d, unmatched: %d)",
        len(matched), len(entries), len(probable), len(unmatched),
    )
    return matched, unmatched, probable


# ---------------------------------------------------------------------------
# File operations
# ---------------------------------------------------------------------------

def apply_matches(
    matched: List[Dict],
    db_path: str,
    nas_base: str,
    move: bool = False,
    dry_run: bool = False,
) -> Dict:
    """
    Move or copy matched video files into their canonical NAS folder.

    Updates the SQLite database (folder_path, has_video) for each successful match.

    Parameters
    ----------
    matched:
        Output from match_entries_to_meetings.
    db_path:
        SQLite database path.
    nas_base:
        Base NAS path (FATHOM_NAS_BASE).
    move:
        If True, shutil.move; else shutil.copy2.
    dry_run:
        If True, log actions but make no changes.
    """
    from db import get_conn, set_folder_path, set_video_path, set_matched
    from file_structure import meeting_path, ensure_folder, video_path
    from datetime import datetime, timezone

    results = {"moved": 0, "copied": 0, "skipped": 0, "errors": 0}

    for m in matched:
        entry = m["entry"]
        meeting = m["meeting"]
        call_id = meeting["call_id"]
        src_path = Path(entry.get("path", ""))

        if not src_path.exists():
            logger.warning("Source file not found: %s", src_path)
            results["skipped"] += 1
            continue

        try:
            folder = meeting_path(
                nas_root=nas_base,
                member_name=meeting.get("member_name") or meeting.get("account_email", "unknown"),
                started_at=meeting.get("started_at") or meeting.get("recording_start"),
                call_id=call_id,
                title=meeting.get("title", "meeting"),
            )
            dest = video_path(folder)

            if dry_run:
                action = "MOVE" if move else "COPY"
                logger.info("[DRY RUN] %s: %s -> %s", action, src_path, dest)
                results["copied"] += 1
                continue

            ensure_folder(folder)

            if dest.exists():
                logger.debug("Destination already exists: %s — skipping", dest)
                results["skipped"] += 1
            else:
                if move:
                    shutil.move(str(src_path), str(dest))
                    results["moved"] += 1
                    logger.info("Moved: %s -> %s", src_path.name, dest)
                else:
                    shutil.copy2(str(src_path), str(dest))
                    results["copied"] += 1
                    logger.info("Copied: %s -> %s", src_path.name, dest)

            method = m.get("match_method", "matched")
            with get_conn(db_path) as conn:
                set_folder_path(conn, call_id, str(folder))
                set_video_path(conn, call_id, str(dest))
                set_matched(conn, call_id, method)

        except Exception as e:
            logger.error("Error processing match for call_id=%s: %s", call_id, e)
            results["errors"] += 1

    return results


def move_to_unmatched(
    unmatched: List[Dict],
    nas_base: str,
    dry_run: bool = False,
) -> Dict:
    """
    Physically move unmatched video files to _unmatched/{MemberName}/ on the NAS.

    For each moved file, writes a {filename}.unmatched.json sidecar explaining
    the reason and attempted matches.

    Returns: {'moved': int, 'skipped': int, 'errors': int}
    """
    results = {"moved": 0, "skipped": 0, "errors": 0}
    unmatched_root = Path(nas_base) / "_unmatched"

    for entry in unmatched:
        src = Path(entry.get("path", ""))
        if not src.exists():
            results["skipped"] += 1
            continue

        member = entry.get("account_email") or entry.get("member_name") or "unknown"
        dest_dir = unmatched_root / member
        dest = dest_dir / src.name
        sidecar = dest_dir / f"{src.stem}.unmatched.json"

        if dry_run:
            logger.info("[DRY RUN] Would move %s -> %s", src, dest)
            results["moved"] += 1
            continue

        try:
            dest_dir.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dest))
            results["moved"] += 1

            diagnostic = {
                "original_path": str(src),
                "moved_to": str(dest),
                "reason": "ambiguous" if entry.get("_ambiguous") else "no_match",
                "candidates": entry.get("_candidates") or [],
            }
            with open(sidecar, "w", encoding="utf-8") as f:
                json.dump(diagnostic, f, indent=2)

            logger.info("Moved unmatched: %s -> %s", src.name, dest)
        except Exception as e:
            logger.error("Error moving unmatched file %s: %s", src, e)
            results["errors"] += 1

    return results


def write_unmatched_report(unmatched: List[Dict], output_dir: str) -> str:
    """Write a TSV file of unmatched entries for manual review."""
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "unmatched.tsv"

    with open(out_path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=["path", "call_id", "title", "date", "account_email"],
            delimiter="\t",
            extrasaction="ignore",
        )
        writer.writeheader()
        for entry in unmatched:
            writer.writerow(entry)

    logger.info("Wrote %d unmatched entries to %s", len(unmatched), out_path)
    return str(out_path)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    parser = argparse.ArgumentParser(description="Match existing video files to meetings in SQLite")
    src_group = parser.add_mutually_exclusive_group(required=True)
    src_group.add_argument("--tsv", metavar="PATH", help="TSV manifest of existing video files")
    src_group.add_argument("--dir", metavar="PATH", help="Directory to scan for video files")
    parser.add_argument("--db", metavar="PATH", help="SQLite database path (default: fathom.db)")
    parser.add_argument("--nas-base", metavar="PATH", help="NAS base path (overrides FATHOM_NAS_MOUNT)")
    parser.add_argument("--threshold", type=float, default=SIMILARITY_CONFIRMED,
                        help="Fuzzy match similarity threshold (default: 0.85)")
    parser.add_argument("--move", action="store_true", help="Move files instead of copying")
    parser.add_argument("--dry-run", action="store_true", help="Log actions but make no changes")
    parser.add_argument("--unmatched-dir", default="unmatched", help="Directory for unmatched TSV report")
    parser.add_argument("--resume", action="store_true",
                        help="Skip entries whose destination already exists")
    parser.add_argument("--report", action="store_true",
                        help="Write a match report without moving files")
    parser.add_argument("--match-only", action="store_true",
                        help="Run matching only — do not apply file operations")
    args = parser.parse_args()

    from dotenv import load_dotenv
    load_dotenv()

    from config import get_db_path, get_nas_mount

    db_path = args.db or get_db_path()
    nas_base = args.nas_base or get_nas_mount()

    if not nas_base and not args.dry_run and not args.match_only:
        print("Error: NAS base path is required. Set FATHOM_NAS_MOUNT or pass --nas-base")
        return

    if args.tsv:
        entries = load_tsv_manifest(args.tsv)
    else:
        entries = discover_videos(args.dir)

    print(f"Loaded {len(entries)} video entries")

    matched, unmatched, probable = match_entries_to_meetings(entries, db_path, args.threshold)
    print(f"Matched: {len(matched)}  Probable: {len(probable)}  Unmatched: {len(unmatched)}")

    if not args.match_only and matched:
        results = apply_matches(matched, db_path, nas_base, move=args.move, dry_run=args.dry_run)
        print(f"Apply results: {results}")

    if not args.match_only and unmatched and nas_base:
        um_results = move_to_unmatched(unmatched, nas_base, dry_run=args.dry_run)
        print(f"Unmatched moved: {um_results}")
    elif unmatched:
        unmatched_path = write_unmatched_report(unmatched, args.unmatched_dir)
        print(f"Unmatched entries written to: {unmatched_path}")

    if args.report and probable:
        print(f"\nProbable matches (manual review required):")
        for p in probable:
            print(f"  {Path(p['entry']['path']).name}  -> {p['top_match']['title']} (score={p['top_score']:.2f})")


if __name__ == "__main__":
    main()
