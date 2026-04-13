# -*- coding: utf-8 -*-
"""
Fathom → Google Sheets ingestion script (v1.5) with Enhanced Filename Logic
-------------------------------------------------------------------------------
Revision highlights (2025-07-04):
• Filename logic: final_filename() helper returns
    - "<SanitizedTitle> - <CallID>.mp4" when CallID == "75100379"
    - "<SanitizedTitle>.mp4" otherwise.
• Duplicate handling: unique_path() appends _1, _2,… if the target exists.
• Both wait_mp4() and direct_requests_download() now rename the file immediately.
• Small cleanup of log lines and bumped to v1.5.
"""

import os
import re
import time
import logging
import requests
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException, NoSuchWindowException
from bs4 import BeautifulSoup
import gspread
from oauth2client.service_account import ServiceAccountCredentials
from gspread.utils import rowcol_to_a1

# ──────────────────────── LOGGING ─────────────────────────
logging.basicConfig(
    level=logging.DEBUG,
    format='%(asctime)s %(levelname)-7s %(message)s',
    datefmt='%H:%M:%S'
)
logger = logging.getLogger(__name__)
logger.info("Starting Fathom→Google Sheets ingestion (v1.5) with enhanced filename logic")

# ───────────────────────── CONFIG ─────────────────────────
GOOGLE_SHEET_ID         = '1nUq3HulUuQwnkPtTTbrREPguB6juVtICwwtlXlxD0fY'
WORKSHEET_NAME          = 'Copy of Copy of Copy of Copy of AuditLogs 1'
CREDENTIALS_FILE        = r'C:\Users\Brian\Documents\Environment\top-reef-460217-n8-a8e2b9a207d4.json'

TARGET_EMAIL            = 'calvin@yokly.gives'
ACCESS_REQUEST_EMAIL    = 'brian.monte@yokly.gives'

EMAIL_COL               = 'Email'
LINK_COL                = 'FathomLink'
VIDEO_TITLE_COL         = 'Video Title'
SUMMARY_COL             = 'Summary'
STATUS_COL              = 'Status'

CHROME_DRIVER_PATH      = r'C:\WebDriver\bin\chromedriver.exe'
CHROME_BINARY_LOCATION  = r'C:\Program Files\Google\Chrome\Application\chrome.exe'
CHROME_USER_DATA_DIR    = r'C:\WebDriver\selenium_profile'
CHROME_PROFILE_DIR      = 'Profile 41'

PAGE_LOAD_TIMEOUT       = 30
ELEMENT_WAIT_TIMEOUT    = 10
DOWNLOAD_TIMEOUT        = 120

DOWNLOAD_DIR = r'C:\Users\Brian\Downloads'   # <— new absolute path
os.makedirs(DOWNLOAD_DIR, exist_ok=True)
logger.debug("Download directory set to %s", DOWNLOAD_DIR)

# ────────────────── GOOGLE SHEETS AUTH ──────────────────────
logger.debug("Authenticating with Google Sheets API using credentials: %s", CREDENTIALS_FILE)
scope = [
    'https://spreadsheets.google.com/feeds',
    'https://www.googleapis.com/auth/drive'
]
creds = ServiceAccountCredentials.from_json_keyfile_name(CREDENTIALS_FILE, scope)
ws = gspread.authorize(creds).open_by_key(GOOGLE_SHEET_ID).worksheet(WORKSHEET_NAME)
logger.debug("Opened worksheet '%s' (ID: %s)", WORKSHEET_NAME, GOOGLE_SHEET_ID)

# ──────────────── PATCH: ensure unique headers ───────────────
headers_raw = ws.row_values(1)
headers = [
    h if h.strip() else f'__BLANK_{i}__'
    for i, h in enumerate(headers_raw, start=1)
]
idx = {h: i for i, h in enumerate(headers, start=1)}
if STATUS_COL not in idx:
    ws.update_cell(1, len(headers) + 1, STATUS_COL)
    headers.append(STATUS_COL)
    idx[STATUS_COL] = len(headers)
    logger.debug("Added missing STATUS column at position %d", idx[STATUS_COL])

# ────────────────── SELENIUM LAUNCH ───────────────────────
logger.debug("Configuring ChromeDriver with profile: %s", CHROME_PROFILE_DIR)
opts = Options()
opts.binary_location = CHROME_BINARY_LOCATION
opts.add_experimental_option("prefs", {
    "download.default_directory": DOWNLOAD_DIR,
    "download.prompt_for_download": False,
    "download.directory_upgrade": True,
    "safebrowsing.enabled": True,
})
opts.add_argument(f"--user-data-dir={CHROME_USER_DATA_DIR}")
opts.add_argument(f"--profile-directory={CHROME_PROFILE_DIR}")
opts.add_argument('--no-sandbox')
opts.add_argument('--disable-dev-shm-usage')
opts.add_argument('--remote-debugging-port=9222')
service = Service(CHROME_DRIVER_PATH)
driver = webdriver.Chrome(service=service, options=opts)
driver.set_page_load_timeout(PAGE_LOAD_TIMEOUT)
MAIN_HANDLE = driver.current_window_handle

# ────────────────── UTILITY HELPERS ───────────────────────

def sanitize(s: str) -> str:
    """Sanitize a string to use safely as a filename."""
    return re.sub(r'[\\/*?":<>|]', '_', s)

def final_filename(basename: str, call_id: str) -> str:
    """
    "<BasenameFromChrome> - <CallID>.mp4"
    `basename` is taken from the actual file Chrome writes (no extension).
    """
    safe = sanitize(basename)          # replaces only OS-illegal chars
    return f"{safe} - {call_id}.mp4"

def unique_path(directory: str, filename: str) -> str:
    """If filename exists in directory, append _1, _2, … before .mp4."""
    full = os.path.join(directory, filename)
    if not os.path.exists(full):
        return full
    name, ext = os.path.splitext(filename)
    i = 1
    while True:
        candidate = os.path.join(directory, f"{name}_{i}{ext}")
        if not os.path.exists(candidate):
            return candidate
        i += 1

def selenium_cookies() -> dict:
    return {c['name']: c['value'] for c in driver.get_cookies()}

def open_download_tab(url: str):
    before = set(os.listdir(DOWNLOAD_DIR))
    driver.execute_script("window.open(arguments[0], '_blank');", url)
    new_handle = driver.window_handles[-1]
    driver.switch_to.window(new_handle)
    time.sleep(20)
    if "404" in (driver.page_source or ""):
        driver.refresh()
        time.sleep(20)
    driver.switch_to.window(MAIN_HANDLE if MAIN_HANDLE in driver.window_handles else driver.window_handles[0])
    return new_handle, before

def wait_mp4(before, title_unused: str, call_id: str, timeout=DOWNLOAD_TIMEOUT):
    logger.debug("wait_mp4(): monitoring %s for new .mp4", DOWNLOAD_DIR)
    start = time.time()
    while time.time() - start < timeout:
        now = set(os.listdir(DOWNLOAD_DIR))
        done    = [f for f in now - before if f.endswith('.mp4')]
        partial = [f for f in now - before if f.endswith('.crdownload')]

        logger.debug("wait_mp4(): seen done=%s partial=%s", done, partial)

        if done and not partial:
            original_name = done[0]                              # e.g. "Billboard Signs_ Website Improvement - May 13 2025.mp4"
            original_path = os.path.join(DOWNLOAD_DIR, original_name)
            basename      = os.path.splitext(original_name)[0]   # strip .mp4

            logger.debug("wait_mp4(): original file detected %s", original_name)

            target_path = unique_path(
                DOWNLOAD_DIR,
                final_filename(basename, call_id)                # keep full original name, append call-ID
            )
            logger.debug("wait_mp4(): renaming %s → %s", original_path, target_path)

            try:
                os.rename(original_path, target_path)
                logger.info("Renamed download → %s", target_path)
                return target_path
            except Exception as e:
                logger.error("wait_mp4(): rename failed %s → %s : %s", original_path, target_path, e)
                return None
        time.sleep(2)
    logger.warning("wait_mp4(): timeout after %d s", timeout)
    return None

def direct_requests_download(url: str, title: str, call_id: str):
    """HTTP fallback download; then apply final_filename()/unique_path()."""
    logger.debug("HTTP fallback: starting download from %s", url)

    # ── 1. GET request ──────────────────────────────────────────
    try:
        r = requests.get(url, stream=True, cookies=selenium_cookies(), timeout=60)
        r.raise_for_status()
        logger.debug("HTTP fallback: received response %s with %s bytes (chunked)",
                     r.status_code, r.headers.get("Content-Length", "unknown"))
    except Exception as e:
        logger.debug("HTTP fallback: requests download failed: %s", e)
        return None

    # ── 2. Write to temporary file ──────────────────────────────
    tmp_path = os.path.join(DOWNLOAD_DIR, "__tmp__.mp4")
    logger.debug("HTTP fallback: writing stream to temporary file %s", tmp_path)
    try:
        with open(tmp_path, 'wb') as f:
            for chunk in r.iter_content(8192):
                if chunk:
                    f.write(chunk)
        logger.debug("HTTP fallback: finished writing temp file")
    except Exception as e:
        logger.error("HTTP fallback: error writing to %s: %s", tmp_path, e)
        return None

    # ── 3. Compute final filename & ensure uniqueness ───────────
    target_filename = final_filename(title, call_id)
    logger.debug("HTTP fallback: computed base filename %s", target_filename)

    final_path = unique_path(DOWNLOAD_DIR, target_filename)
    logger.debug("HTTP fallback: resolved unique final path %s", final_path)

    # ── 4. Move/rename temp file ────────────────────────────────
    try:
        os.replace(tmp_path, final_path)
        logger.info("HTTP fallback: saved video → %s", final_path)
    except Exception as e:
        logger.error("HTTP fallback: failed to move %s → %s: %s", tmp_path, final_path, e)
        return None

    return final_path

def extract_call_id(u: str) -> str:
    m = re.search(r"/calls/(\d+)", u)
    return m.group(1) if m else None

def maybe_google_signin():
    try:
        btn = WebDriverWait(driver, 5).until(
            EC.element_to_be_clickable((By.XPATH, "//button[contains(., 'Sign in with Google')]"))
        )
        btn.click()
        acct = WebDriverWait(driver, ELEMENT_WAIT_TIMEOUT).until(
            EC.element_to_be_clickable((By.XPATH, f"//div[text()='{TARGET_EMAIL}']"))
        )
        acct.click()
    except TimeoutException:
        pass

def ensure_chronological_view():
    try:
        chrono = WebDriverWait(driver, 3).until(
            EC.element_to_be_clickable((
                By.XPATH,
                "//span[normalize-space()='Chronological' and not(ancestor::*[@aria-selected='true'])]"
            ))
        )
        chrono.click()
        time.sleep(1)
    except TimeoutException:
        pass

# ────────────────── CORE PROCESSOR ───────────────────────

def process_link(url: str):
    cid = extract_call_id(url)
    if not cid:
        return 'No access', 'No access', None, 'NO_ACCESS'

    base = f'https://fathom.video/calls/{cid}'
    for ep in (f"{base}?access_request={ACCESS_REQUEST_EMAIL}", f"{base}/activate_download"):
        try:
            driver.get(ep)
            WebDriverWait(driver, ELEMENT_WAIT_TIMEOUT).until(
                EC.presence_of_element_located((By.TAG_NAME, 'body'))
            )
        except Exception:
            pass

    time.sleep(5)
    try:
        driver.get(url)
        maybe_google_signin()
        ensure_chronological_view()
        WebDriverWait(driver, ELEMENT_WAIT_TIMEOUT).until(
            EC.presence_of_element_located((By.CSS_SELECTOR, 'h2[class*="tracking-tight"], p.mb-3'))
        )
        soup = BeautifulSoup(driver.page_source, 'html.parser')
    except Exception as e:
        logger.warning("Metadata fetch failed for %s: %s", cid, e)
        return 'No access', 'No access', None, 'NO_ACCESS'

    title_tag = soup.find('h2', class_=lambda c: c and 'tracking-tight' in c)
    title = title_tag.get_text(strip=True) if title_tag else f'fathom_{cid}'
    paras = soup.find_all('p', class_='mb-3 text-sm font-normal last:mb-0')
    summary = "\n".join(p.get_text(strip=True) for p in paras) if paras else ''
    status = 'SCRAPED' if title_tag else 'DIRECT_DL'

    new_tab, before = open_download_tab(f"{base}/download")
    mp4_path = wait_mp4(before, title, cid)
    if not mp4_path:
        mp4_path = direct_requests_download(f"{base}/download", title, cid)
        if mp4_path:
            status = 'DIRECT_DL'
        elif status == 'DIRECT_DL':
            status = 'NO_ACCESS'

    try:
        driver.switch_to.window(new_tab)
        driver.close()
    except NoSuchWindowException:
        pass
    finally:
        driver.switch_to.window(MAIN_HANDLE if MAIN_HANDLE in driver.window_handles else driver.window_handles[0])

    return title, summary, mp4_path, status

# ─────────────────── MAIN LOOP ───────────────────────────
logger.info("Starting sheet polling loop …")
try:
    while True:
        try:
            records = ws.get_all_records(expected_headers=headers)
        except gspread.exceptions.GSpreadException as e:
            logger.error("Sheet read failed: %s – retrying in 60s", e)
            time.sleep(60)
            continue

        pending = [
            (i + 2, r)
            for i, r in enumerate(records)
            if r.get(EMAIL_COL) == TARGET_EMAIL and not r.get(VIDEO_TITLE_COL)
        ]
        if not pending:
            logger.info("No new rows; sleeping 5 min …")
            time.sleep(300)
            continue

        for row, rec in pending:
            link = (rec.get(LINK_COL) or '').strip()
            if not link:
                vals = ['', '', 'NO_LINK']
            else:
                title, summary, _, status = process_link(link)
                vals = [title, summary, status]

            rng = f"{rowcol_to_a1(row, idx[VIDEO_TITLE_COL])}:{rowcol_to_a1(row, idx[STATUS_COL])}"
            ws.update(range_name=rng, values=[vals])

        logger.info("Batch complete; sleeping 5 min …")
        time.sleep(300)

except KeyboardInterrupt:
    logger.info("Interrupted by user; shutting down …")
finally:
    try:
        driver.quit()
        logger.info("ChromeDriver quit successfully")
    except Exception as e:
        logger.error("Error quitting ChromeDriver: %s", e)
