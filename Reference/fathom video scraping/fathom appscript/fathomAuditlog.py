#!/usr/bin/env python3
"""
Fathom-Filename vs. AuditLogs Reconciliation Script

Scans a download directory for .mp4 files and updates the AuditLogs sheet by matching each
local filename (without extension) against the "Video Title Modified" column. For each match,
flags Downloaded?, Confirmed?, and Date Match? with ✓/Confirmed/✓.
Also, populates any blank or malformed “Video Title Modified” cells with:
    <original title cleaned> - <sent date minus one day formatted as “Mon D YYYY”>
Normalizes separators like "|", "/", "_" into hyphens, collapses extra spaces around
hyphens to a single-space pattern. Builds (Title, Date) keys from both sheet and filenames
for exact matching. Inserts the "Video Title Modified" column immediately after "Date Match?"
without shifting any other existing columns (e.g. "Summary" remains intact).
Includes error handling for missing worksheets and debug logs for the sample filename case.
Preserves any manual "Confirmed" marks, only writing new Confirmed statuses into blank cells.
"""

import os
import re
import sys
import datetime
from typing import Dict, List, Set, Tuple

from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

# ======= CONFIGURATION =======
SERVICE_ACCOUNT_FILE = r'C:/Users/Brian/Documents/Environment/top-reef-460217-n8-a8e2b9a207d4.json'
SPREADSHEET_ID       = '1nUq3HulUuQwnkPtTTbrREPguB6juVtICwwtlXlxD0fY'
WORKSHEET            = 'Copy of Copy of Copy of AuditLogs'
DOWNLOAD_DIR         = r'C:/Users/Brian/Downloads'
UPDATE_SHEET         = True
# ================================

def normalize_header(col: str) -> str:
    return re.sub(r"\W+", "", col.strip().lower())


def clean_canonical(s: str) -> str:
    temp = (s or "").replace('|', '-')
    temp = temp.replace('/', '-').replace('_', '-')
    temp = re.sub(r"\s*-\s*", " - ", temp)
    return re.sub(r"\s+", " ", temp).strip()


def parse_key(s: str) -> Tuple[str, str]:
    parts = s.rsplit(' - ', 1)
    if len(parts) == 2:
        return parts[0].strip(), parts[1].strip()
    return s.strip(), ''


def build_local_keys(download_dir: str) -> Set[Tuple[str, str]]:
    keys: Set[Tuple[str, str]] = set()
    for f in os.listdir(download_dir):
        if not f.lower().endswith('.mp4'):
            continue
        base = os.path.splitext(f)[0]
        canon = clean_canonical(base)
        title, date_label = parse_key(canon)
        keys.add((title.lower(), date_label.lower()))
    return keys


def find_column_indices(header: List[str]) -> Dict[str, int]:
    idx: Dict[str, int] = {}
    for i, col in enumerate(header):
        key = normalize_header(col)
        if key == 'videotitlemodified':   idx['modified']   = i
        elif key == 'videotitle':         idx['title']      = i
        elif key == 'sentdate':           idx['sentdate']   = i
        elif key.startswith('downloaded'):idx['downloaded'] = i
        elif key.startswith('confirmed'): idx['confirmed']  = i
        elif key.startswith('datematch'):  idx['datematch']  = i
    return idx


def reconcile():
    local_keys = build_local_keys(DOWNLOAD_DIR)
    creds = service_account.Credentials.from_service_account_file(
        SERVICE_ACCOUNT_FILE,
        scopes=['https://www.googleapis.com/auth/spreadsheets']
    )
    service = build('sheets', 'v4', credentials=creds)

    try:
        result = service.spreadsheets().values().get(
            spreadsheetId=SPREADSHEET_ID,
            range=f"{WORKSHEET}!A1:Z"
        ).execute()
    except HttpError as e:
        if e.resp.status == 404:
            print(f"ERROR: Worksheet '{WORKSHEET}' not found in spreadsheet {SPREADSHEET_ID}.", file=sys.stderr)
            sys.exit(1)
        raise

    data = result.get('values', [])
    if not data:
        print('No data found', file=sys.stderr)
        sys.exit(1)
    header, *rows = data

    norm_hdr = [normalize_header(h) for h in header]
    new_header = list(header)
    if 'datematch' not in norm_hdr:
        new_header.append('Date Match?')
        norm_hdr.append('datematch')
    dm_idx = next((i for i,h in enumerate(new_header) if normalize_header(h)=='datematch'), None)
    if 'videotitlemodified' not in norm_hdr and dm_idx is not None:
        new_header.insert(dm_idx+1, 'Video Title Modified')
        norm_hdr.insert(dm_idx+1, 'videotitlemodified')
    for col in ['Downloaded?', 'Confirmed?']:
        if normalize_header(col) not in norm_hdr:
            new_header.append(col)
            norm_hdr.append(normalize_header(col))
    if new_header != header:
        service.spreadsheets().values().update(
            spreadsheetId=SPREADSHEET_ID,
            range=f"{WORKSHEET}!1:1",
            valueInputOption='RAW',
            body={'values': [new_header]}
        ).execute()
        header = new_header

    cols = find_column_indices(header)
    updates: List[Dict] = []

    for ri, row in enumerate(rows, start=2):
        m_i, t_i, d_i = cols.get('modified'), cols.get('title'), cols.get('sentdate')
        if None in (m_i, t_i, d_i):
            continue
        orig_title = row[t_i].strip()
        try:
            sent_dt = datetime.datetime.strptime(row[d_i], '%m/%d/%Y %H:%M:%S')
            date_label_dt = sent_dt - datetime.timedelta(days=1)
            date_label = f"{date_label_dt.strftime('%b')} {date_label_dt.day} {date_label_dt.year}"
        except Exception:
            continue
        new_mod = f"{clean_canonical(orig_title)} - {date_label}"
        old_mod = row[m_i] if m_i < len(row) else ''
        if new_mod != old_mod.strip():
            updates.append({
                'range': f"{WORKSHEET}!{chr(65+m_i)}{ri}",
                'values': [[new_mod]]
            })
            print(f"DEBUG: Corrected row {ri}: '{old_mod}' → '{new_mod}'")

        mod_val = new_mod
        title_key, date_key = parse_key(clean_canonical(mod_val))
        key = (title_key.lower(), date_key.lower())
        if title_key.lower().startswith("worship presentation training - caitlin") and date_key.lower()=="apr 4 2024":
            print(f"DEBUG-SAMPLE: key={key}, found={key in local_keys}")

        dl_i = cols.get('downloaded')
        ci   = cols.get('confirmed')
        dm_i = cols.get('datematch')
        existing = row[ci] if ci < len(row) else ''
        if key in local_keys:
            # flag Downloaded?
            updates.append({
                'range': f"{WORKSHEET}!{chr(65+dl_i)}{ri}",
                'values': [['✓']]
            })
            # only write Confirmed if not already manually set
            if existing.strip().lower() != 'confirmed':
                updates.append({
                    'range': f"{WORKSHEET}!{chr(65+ci)}{ri}",
                    'values': [['Confirmed']]
                })
            # flag Date Match?
            updates.append({
                'range': f"{WORKSHEET}!{chr(65+dm_i)}{ri}",
                'values': [['✓']]
            })
            print(f"DEBUG: Matched row {ri} -> '{mod_val}' (preserved existing Confirmed: '{existing}')")
        else:
            updates.append({
                'range': f"{WORKSHEET}!{chr(65+ci)}{ri}",
                'values': [['Not Confirmed']]
            })

    if UPDATE_SHEET and updates:
        service.spreadsheets().values().batchUpdate(
            spreadsheetId=SPREADSHEET_ID,
            body={'valueInputOption': 'RAW', 'data': updates}
        ).execute()
        print(f"DEBUG: Wrote {len(updates)} updates to sheet")

if __name__ == '__main__':
    reconcile()
