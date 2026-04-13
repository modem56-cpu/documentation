"""
Fathom video downloader (browser-based).

Uses Playwright to intercept the video streaming URL on a Fathom recording page,
then downloads the file via the requests library with progress tracking.

Downloads are written to .part files first, then renamed on completion to prevent
partial files from appearing as valid videos.

Usage:
    from scraper import download_video
    path = download_video(call_id, fathom_url, dest_folder, session_state_path)
"""

import logging
import os
from pathlib import Path
from typing import Optional
import requests

logger = logging.getLogger(__name__)

FATHOM_VIDEO_CONTENT_TYPES = ("video/mp4", "video/webm", "application/octet-stream")
CHUNK_SIZE = 1024 * 1024  # 1 MB
DOWNLOAD_TIMEOUT = int(os.getenv("FATHOM_DOWNLOAD_TIMEOUT", "3600"))  # seconds


def download_video(
    call_id: str,
    fathom_url: str,
    dest_folder: str,
    session_state_path: Optional[str] = None,
    email: Optional[str] = None,
) -> Optional[str]:
    """
    Download the video for a Fathom recording to dest_folder.

    Steps:
    1. Open the recording page in a browser.
    2. Intercept the video streaming URL (MP4/WebM).
    3. Download the file via requests (streaming) to a .part file.
    4. Rename .part → final filename on success.

    Parameters
    ----------
    call_id:
        The Fathom call/recording ID (used as filename).
    fathom_url:
        The Fathom recording page URL.
    dest_folder:
        Local directory where the video should be saved.
    session_state_path:
        Optional Playwright session state file for authentication.
    email:
        Account email (used to load/save session state).

    Returns
    -------
    Absolute path to the downloaded file, or None on failure.
    """
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        logger.error("playwright not installed. Run: pip install playwright && playwright install firefox")
        return None

    dest = Path(dest_folder)
    dest.mkdir(parents=True, exist_ok=True)

    video_url = _intercept_video_url(fathom_url, session_state_path, email)
    if not video_url:
        logger.error("Could not find video URL for call_id=%s", call_id)
        return None

    return _download_from_url(video_url, call_id, dest)


def _intercept_video_url(
    fathom_url: str,
    session_state_path: Optional[str],
    email: Optional[str],
) -> Optional[str]:
    """
    Open the recording page and intercept the direct video URL.

    Fathom loads the video via an <video src="..."> or a streaming request.
    We intercept network requests matching video content types.
    """
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return None

    from browser import launch_browser, new_context, is_session_valid, virtual_display

    intercepted: list = []

    def _on_response(response):
        content_type = response.headers.get("content-type", "")
        url = response.url
        if any(ct in content_type for ct in FATHOM_VIDEO_CONTENT_TYPES):
            if "blob:" not in url and url not in intercepted:
                logger.debug("Intercepted video URL: %s (content-type: %s)", url, content_type)
                intercepted.append(url)
        # Also catch direct .mp4/.webm URLs without content-type match
        if (".mp4" in url or ".webm" in url) and url not in intercepted:
            if "blob:" not in url:
                intercepted.append(url)

    with sync_playwright() as p:
        with virtual_display():
            browser = launch_browser(p)
            context = new_context(browser, email or "anon", session_state_path)
            page = context.new_page()
            page.on("response", _on_response)

            try:
                logger.info("Opening recording page: %s", fathom_url)
                page.goto(fathom_url, timeout=30000)
                page.wait_for_load_state("networkidle", timeout=20000)

                if not is_session_valid(page):
                    logger.error("Not authenticated — cannot access recording page")
                    return None

                # Wait a bit for the video player to initialise and trigger requests
                page.wait_for_timeout(5000)

                # Also check <video> element src attribute
                video_src = page.evaluate(
                    "() => { const v = document.querySelector('video'); return v ? v.src : null; }"
                )
                if video_src and video_src.startswith("http") and "blob:" not in video_src:
                    if video_src not in intercepted:
                        intercepted.append(video_src)

            except Exception as e:
                logger.error("Error intercepting video URL: %s", e)
            finally:
                context.close()
                browser.close()

    if not intercepted:
        logger.warning("No video URL intercepted for %s", fathom_url)
        return None

    # Prefer the longest URL (usually the full file rather than a segment)
    return max(intercepted, key=len)


def _download_from_url(url: str, call_id: str, dest: Path) -> Optional[str]:
    """Stream-download a video file, writing to a .part file first."""
    # Determine extension from URL
    ext = "mp4"
    url_lower = url.lower().split("?")[0]
    if ".webm" in url_lower:
        ext = "webm"
    elif ".mov" in url_lower:
        ext = "mov"

    final_path = dest / f"{call_id}.{ext}"
    part_path = dest / f"{call_id}.{ext}.part"

    if final_path.exists():
        logger.info("Video already exists at %s — skipping download", final_path)
        return str(final_path)

    logger.info("Downloading video for call_id=%s to %s", call_id, part_path)

    try:
        with requests.get(url, stream=True, timeout=DOWNLOAD_TIMEOUT) as resp:
            resp.raise_for_status()
            total = int(resp.headers.get("content-length", 0))
            downloaded = 0

            with open(part_path, "wb") as f:
                for chunk in resp.iter_content(chunk_size=CHUNK_SIZE):
                    if chunk:
                        f.write(chunk)
                        downloaded += len(chunk)
                        if total > 0:
                            pct = downloaded * 100 // total
                            print(f"\r  Downloading... {pct}% ({downloaded // 1024 // 1024}MB / {total // 1024 // 1024}MB)", end="", flush=True)

            print()  # newline after progress

        # Rename part → final
        part_path.rename(final_path)
        logger.info("Download complete: %s (%.1f MB)", final_path, final_path.stat().st_size / 1024 / 1024)
        return str(final_path)

    except Exception as e:
        logger.error("Download failed for call_id=%s: %s", call_id, e)
        if part_path.exists():
            try:
                part_path.unlink()
            except OSError:
                pass
        return None


def scrape_missing_videos(accounts: list, db_path: str) -> dict:
    """
    Entry point called by run.py. Fetches meetings missing video from the DB
    and downloads each one using the appropriate account's session.

    Returns: {'downloaded': int, 'skipped': int, 'failed': int, 'inaccessible': int}
    """
    from db import get_conn, get_meetings_missing_video

    with get_conn(db_path) as conn:
        missing = [dict(r) for r in get_meetings_missing_video(conn)]

    if not missing:
        return {"downloaded": 0, "skipped": 0, "failed": 0, "inaccessible": 0}

    account_by_email = {a.email: a for a in accounts}

    downloaded = 0
    skipped = 0
    failed = 0
    inaccessible = 0

    for row in missing:
        member_email = row["member_email"] or ""
        account = account_by_email.get(member_email)
        session_path = account.session_file if account else None

        result = scrape_one(
            call_id=row["call_id"],
            fathom_url=row.get("fathom_url") or f"https://fathom.video/calls/{row['call_id']}",
            dest_folder=row["folder_path"],
            db_path=db_path,
            session_path=session_path,
            email=member_email,
        )
        if result == "downloaded":
            downloaded += 1
        elif result == "inaccessible":
            inaccessible += 1
        elif result == "skipped":
            skipped += 1
        else:
            failed += 1

    return {"downloaded": downloaded, "skipped": skipped, "failed": failed, "inaccessible": inaccessible}


def scrape_one(
    call_id: str,
    fathom_url: str,
    dest_folder: str,
    db_path: str,
    session_path: Optional[str] = None,
    email: Optional[str] = None,
) -> str:
    """
    Download the video for a single meeting and persist the path to the DB.

    Returns: 'downloaded' | 'skipped' | 'failed' | 'inaccessible'
    """
    from db import get_conn, set_video_path, set_meeting_accessible
    from file_structure import video_path as _video_path

    if not fathom_url or not dest_folder:
        logger.debug("Skipping call_id=%s: missing fathom_url or folder_path", call_id)
        return "skipped"

    result = download_video(call_id, fathom_url, dest_folder, session_path, email)

    with get_conn(db_path) as conn:
        if result:
            set_video_path(conn, call_id, str(result))
            return "downloaded"
        else:
            return "failed"


def batch_download(
    meetings: list,
    db_path: str,
    session_file_by_email: Optional[dict] = None,
    # legacy alias
    session_state_by_email: Optional[dict] = None,
) -> dict:
    """
    Download videos for a list of meetings (as dicts with call_id, fathom_url, member_email, folder_path).

    Returns: {'downloaded': int, 'skipped': int, 'failed': int, 'inaccessible': int}
    """
    from db import get_conn, set_video_path, set_meeting_accessible
    from file_structure import video_path as _video_path

    session_map = session_file_by_email or session_state_by_email or {}

    downloaded = 0
    skipped = 0
    failed = 0
    inaccessible = 0

    for m in meetings:
        if isinstance(m, dict):
            call_id = m.get("call_id", "")
            fathom_url = m.get("fathom_url") or m.get("url") or ""
            folder = m.get("folder_path") or ""
            email = m.get("member_email") or m.get("account_email") or ""
        else:
            call_id = m[0]
            fathom_url = ""
            folder = ""
            email = ""

        if not fathom_url or not folder:
            logger.debug("Skipping call_id=%s: missing fathom_url or folder_path", call_id)
            skipped += 1
            continue

        session_path = session_map.get(email)
        dest_folder = folder
        result = download_video(call_id, fathom_url, dest_folder, session_path, email)

        with get_conn(db_path) as conn:
            if result:
                downloaded += 1
                set_video_path(conn, call_id, str(result))
            else:
                # Could not download — mark inaccessible if it was a permission error
                failed += 1

    return {"downloaded": downloaded, "skipped": skipped, "failed": failed, "inaccessible": inaccessible}
