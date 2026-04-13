"""
Configuration loader for fathom-sync.
Reads accounts from accounts.json and settings from .env.
"""

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).parent


@dataclass
class Account:
    email: str
    google_password: str
    display_name: str
    api_key: Optional[str]
    session_file: str
    active: bool = True
    needs_reauth: bool = False
    webhook_id: Optional[str] = None
    webhook_secret: Optional[str] = None


def _decrypt_accounts_file(path: Path) -> list:
    """Decrypt an encrypted accounts file using FATHOM_ACCOUNTS_KEY."""
    key = os.getenv("FATHOM_ACCOUNTS_KEY")
    if not key:
        raise RuntimeError(
            "FATHOM_ACCOUNTS_KEY not set in .env. "
            "Cannot decrypt accounts.json.enc."
        )
    from cryptography.fernet import Fernet
    fernet = Fernet(key.encode())
    with open(path, "rb") as f:
        encrypted = f.read()
    decrypted = fernet.decrypt(encrypted)
    return json.loads(decrypted.decode("utf-8"))


def load_accounts() -> List[Account]:
    """
    Load accounts from encrypted accounts.json.enc (preferred)
    or plaintext accounts.json (fallback).

    Filters out:
    - Entries with no email
    - Entries with active=False
    """
    # Prefer encrypted file
    enc_path = Path(os.getenv("FATHOM_ACCOUNTS_PATH", str(BASE_DIR / "accounts.json.enc")))
    plain_path = BASE_DIR / "accounts.json"

    if enc_path.suffix == ".enc" and enc_path.exists():
        raw = _decrypt_accounts_file(enc_path)
    elif plain_path.exists():
        with open(plain_path, "r", encoding="utf-8") as f:
            raw = json.load(f)
    else:
        raise FileNotFoundError(
            f"No accounts file found. Expected accounts.json.enc at {enc_path} "
            f"or accounts.json at {plain_path}."
        )

    accounts = []
    for entry in raw:
        if not entry.get("email"):
            print(f"Skipping account '{entry.get('display_name', 'unnamed')}': missing email")
            continue
        if not entry.get("active", True):
            continue
        # Accept both 'google_password' and legacy 'password' key
        google_password = entry.get("google_password") or entry.get("password") or ""
        display_name = entry.get("display_name") or entry.get("name") or ""
        session_file = entry.get("session_file") or entry.get("session_state_path") or ""
        accounts.append(Account(
            email=entry["email"],
            google_password=google_password,
            display_name=display_name,
            api_key=entry.get("api_key") or None,
            session_file=session_file,
            active=bool(entry.get("active", True)),
            needs_reauth=bool(entry.get("needs_reauth", False)),
            webhook_id=entry.get("webhook_id") or None,
            webhook_secret=entry.get("webhook_secret") or None,
        ))

    return accounts


def save_accounts(accounts: List[Account], accounts_file: Optional[str] = None) -> None:
    """Persist the accounts list to encrypted accounts.json.enc."""
    data = []
    for acct in accounts:
        data.append({
            "email": acct.email,
            "google_password": acct.google_password,
            "display_name": acct.display_name,
            "api_key": acct.api_key,
            "session_file": acct.session_file,
            "active": acct.active,
            "needs_reauth": acct.needs_reauth,
            "webhook_id": acct.webhook_id,
            "webhook_secret": acct.webhook_secret,
        })
    plaintext = json.dumps(data, indent=2)

    # Always save as encrypted
    enc_path = Path(accounts_file or os.getenv(
        "FATHOM_ACCOUNTS_PATH", str(BASE_DIR / "accounts.json.enc")
    ))
    key = os.getenv("FATHOM_ACCOUNTS_KEY")
    if key:
        from cryptography.fernet import Fernet
        fernet = Fernet(key.encode())
        encrypted = fernet.encrypt(plaintext.encode("utf-8"))
        with open(enc_path, "wb") as f:
            f.write(encrypted)
        print(f"Saved {len(accounts)} account(s) to {enc_path} (encrypted)")
    else:
        # Fallback to plaintext if no key configured
        plain_path = BASE_DIR / "accounts.json"
        with open(plain_path, "w", encoding="utf-8") as f:
            f.write(plaintext)
        print(f"WARNING: FATHOM_ACCOUNTS_KEY not set -- saved plaintext to {plain_path}")


def get_db_path() -> str:
    return os.getenv("FATHOM_DB_PATH", str(BASE_DIR / "fathom.db"))


def get_nas_mount() -> str:
    return os.getenv("FATHOM_NAS_MOUNT", "/mnt/fathom")


def get_lookback_days() -> int:
    return int(os.getenv("DEFAULT_LOOKBACK_DAYS", "90"))


def get_session_dir() -> str:
    return os.getenv("FATHOM_SESSION_DIR", str(BASE_DIR / "sessions"))
