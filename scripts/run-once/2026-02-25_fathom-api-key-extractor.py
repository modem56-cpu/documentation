#!/usr/bin/env python3
"""
Fathom API Key Extractor
========================
Automates Firefox (via Playwright) to log in to Fathom, navigate to
Settings > API Settings, generate/capture an API key, and save it to
accounts.json.

SSO strategy:
  - Attempts fully automated Google OAuth login.
  - Falls back to a manual-pause prompt for any other SSO provider,
    or when Google 2FA / device verification cannot be bypassed.

Usage:
    # Single account (interactive prompts)
    python scripts/run-once/2026-02-25_fathom-api-key-extractor.py

    # Single account (email pre-filled)
    python scripts/run-once/2026-02-25_fathom-api-key-extractor.py user@company.com

    # Batch mode — process all rows in a CSV
    python scripts/run-once/2026-02-25_fathom-api-key-extractor.py --csv fathom-logins.csv

CSV format:
    See fathom-logins.example.csv for the template.
    Columns: name, email, auth_type, password, totp_secret, generate_new_key
    auth_type values: google_sso | email_password
    totp_secret: base32 TOTP secret (leave blank if not using authenticator app)
    generate_new_key: yes | no

Requirements (separate from main project deps):
    pip install playwright pyotp
    playwright install firefox
"""

import asyncio
import csv
import getpass
import json
import re
import sys
from pathlib import Path

try:
    from playwright.async_api import async_playwright
    from playwright.async_api import TimeoutError as PlaywrightTimeout
except ImportError:
    print("ERROR: playwright is not installed.")
    print("  pip install playwright pyotp")
    print("  playwright install firefox")
    sys.exit(1)

try:
    import pyotp
    _PYOTP_AVAILABLE = True
except ImportError:
    _PYOTP_AVAILABLE = False

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

ROOT = Path(__file__).resolve().parents[2]
ACCOUNTS_FILE = ROOT / "accounts.json"

FATHOM_BASE = "https://app.fathom.video"
LOGIN_URL = f"{FATHOM_BASE}/login"
API_SETTINGS_URL = f"{FATHOM_BASE}/settings/api"

# Fathom API key pattern: alphanumeric segment, dot, long alphanumeric+underscore segment
# Example: 9JrDxGInKlTBEtJBOhFk6g.enHDZDfpr3izUrE9KXPfUlkoUFs5V0K0bQZx5q9RG1E
FATHOM_KEY_RE = re.compile(r"[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{20,}")


# ---------------------------------------------------------------------------
# CSV loader
# ---------------------------------------------------------------------------

def load_csv(path: Path) -> list[dict]:
    """
    Load fathom-logins.csv and return a list of account dicts.
    Expected columns: name, email, auth_type, password, totp_secret, generate_new_key
    """
    required = {"name", "email", "auth_type", "password"}
    rows = []
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        if not required.issubset(set(reader.fieldnames or [])):
            missing = required - set(reader.fieldnames or [])
            print(f"ERROR: CSV is missing required columns: {missing}")
            sys.exit(1)
        for i, row in enumerate(reader, start=2):
            if not row.get("email") or not row.get("auth_type"):
                print(f"  Skipping row {i}: missing email or auth_type")
                continue
            rows.append({
                "name": row.get("name", "").strip() or row["email"].strip(),
                "email": row["email"].strip(),
                "auth_type": row["auth_type"].strip().lower(),
                "password": row.get("password", "").strip(),
                "totp_secret": row.get("totp_secret", "").strip(),
                "generate_new_key": row.get("generate_new_key", "yes").strip().lower() != "no",
            })
    return rows


# ---------------------------------------------------------------------------
# TOTP helper
# ---------------------------------------------------------------------------

def _get_totp_code(secret: str) -> str | None:
    """Generate a current TOTP code from a base32 secret, or None if unavailable."""
    if not secret:
        return None
    if not _PYOTP_AVAILABLE:
        print("  [2FA] pyotp not installed — cannot auto-generate TOTP code.")
        print("  Install with: pip install pyotp")
        return None
    try:
        return pyotp.TOTP(secret).now()
    except Exception as exc:
        print(f"  [2FA] TOTP generation failed: {exc}")
        return None


# ---------------------------------------------------------------------------
# accounts.json helpers
# ---------------------------------------------------------------------------

def _load_accounts() -> list:
    if not ACCOUNTS_FILE.exists():
        return []
    with open(ACCOUNTS_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def _save_accounts(accounts: list) -> None:
    with open(ACCOUNTS_FILE, "w", encoding="utf-8") as f:
        json.dump(accounts, f, indent=2)
        f.write("\n")
    print(f"  Saved to {ACCOUNTS_FILE}")


def _upsert_account(email: str, name: str, api_key: str) -> None:
    accounts = _load_accounts()
    for account in accounts:
        if account.get("email") == email:
            account["api_key"] = api_key
            if name:
                account["name"] = name
            _save_accounts(accounts)
            print(f"  Updated existing account: {email}")
            return
    accounts.append({"name": name or email, "email": email, "api_key": api_key})
    _save_accounts(accounts)
    print(f"  Added new account: {email}")


# ---------------------------------------------------------------------------
# Browser automation helpers
# ---------------------------------------------------------------------------

async def _fill_and_next(page, selector: str, value: str, timeout: int = 8_000) -> bool:
    """Fill a field and press Enter. Returns False if field not found."""
    try:
        field = page.locator(selector).first
        await field.wait_for(timeout=timeout)
        await field.fill(value)
        await page.keyboard.press("Enter")
        return True
    except PlaywrightTimeout:
        return False


async def _handle_google_sso(page, email: str, password: str, totp_secret: str = "") -> bool:
    """
    Attempt to complete a Google OAuth flow automatically.
    Returns True if Google login was detected and attempted.
    totp_secret: base32 TOTP secret; if provided, auto-generates the 2FA code.
    """
    try:
        await page.wait_for_url("*://accounts.google.com/**", timeout=12_000)
    except PlaywrightTimeout:
        return False  # Not a Google SSO flow

    print("  [Google SSO] Detected — entering credentials...")

    # Step 1: email
    if not await _fill_and_next(page, 'input[type="email"]', email):
        print("  [Google SSO] Could not find email field.")
        return False

    await asyncio.sleep(1.5)

    # Step 2: password (Google shows it on a separate screen)
    if not await _fill_and_next(page, 'input[type="password"]', password, timeout=10_000):
        print("  [Google SSO] Could not find password field.")
        return False

    print("  [Google SSO] Credentials submitted — waiting for redirect or 2FA...")
    await asyncio.sleep(3)

    # Step 3: If still on Google, there may be 2FA / device verification
    if "accounts.google.com" in page.url:
        # Check for a TOTP / code input
        try:
            totp_field = page.locator(
                'input[type="tel"], input[aria-label*="code" i], '
                'input[aria-label*="authenticator" i]'
            ).first
            await totp_field.wait_for(timeout=5_000)

            # Prefer auto-generated TOTP, fall back to manual entry
            code = _get_totp_code(totp_secret)
            if code:
                print(f"  [Google 2FA] Auto-generated TOTP code.")
            else:
                code = input("  [Google 2FA] Enter your authenticator code: ").strip()

            await totp_field.fill(code)
            await page.keyboard.press("Enter")
            await asyncio.sleep(3)
        except PlaywrightTimeout:
            pass  # No TOTP field — might be a "verify it's you" screen or already done

        if "accounts.google.com" in page.url:
            print("\n  [Google SSO] Still on Google — may need device verification or")
            print("  another step that cannot be automated.")
            print("  Please complete it in the browser window, then press Enter.")
            input("  Press Enter after completing Google verification: ")

    return True


async def _wait_for_fathom_dashboard(page) -> bool:
    """Wait until the URL is inside the Fathom app (not on a login/auth page)."""
    print("  Waiting for login to complete...")
    try:
        # Wait up to 90s for user to complete any manual SSO steps
        await page.wait_for_function(
            """() => {
                const u = window.location.href;
                return u.includes('app.fathom.video') &&
                       !u.includes('/login') &&
                       !u.includes('/auth') &&
                       !u.includes('accounts.google.com');
            }""",
            timeout=90_000,
        )
        return True
    except PlaywrightTimeout:
        return False


async def _extract_key_from_page(page) -> str | None:
    """
    Scan the current page's text content for a Fathom-shaped API key.
    Checks input values, visible text, and code elements.
    """
    # 1. Check all input[readonly] values
    inputs = page.locator("input[readonly], input[type='text'][disabled]")
    count = await inputs.count()
    for i in range(count):
        try:
            val = await inputs.nth(i).input_value()
            if val and FATHOM_KEY_RE.search(val):
                return FATHOM_KEY_RE.search(val).group()
        except Exception:
            continue

    # 2. Check code / pre elements
    for selector in ["code", "pre", "[class*='key']", "[class*='token']", "[class*='api']"]:
        elements = page.locator(selector)
        count = await elements.count()
        for i in range(count):
            try:
                text = await elements.nth(i).text_content()
                if text:
                    match = FATHOM_KEY_RE.search(text)
                    if match:
                        return match.group()
            except Exception:
                continue

    # 3. Scan full page text as a last resort
    try:
        body_text = await page.locator("body").text_content()
        if body_text:
            match = FATHOM_KEY_RE.search(body_text)
            if match:
                return match.group()
    except Exception:
        pass

    return None


async def _capture_api_key(page, generate_new: bool) -> str | None:
    """Navigate to API settings, optionally generate a key, then capture it."""
    print(f"  Navigating to {API_SETTINGS_URL} ...")
    await page.goto(API_SETTINGS_URL)
    await page.wait_for_load_state("networkidle", timeout=20_000)

    if generate_new:
        # Look for a generate / create / add button
        btn = page.locator(
            'button:has-text("Generate"), button:has-text("Create"), '
            'button:has-text("New API Key"), button:has-text("Add API Key"), '
            'button:has-text("Add"), a:has-text("Generate")'
        ).first
        try:
            await btn.wait_for(timeout=8_000)
            await btn.click()
            print("  Clicked 'Generate' button — waiting for key to appear...")
            await asyncio.sleep(2)
        except PlaywrightTimeout:
            print("  Could not find a 'Generate' button — will try to read an existing key.")

    # Attempt to extract the key from the page
    key = await _extract_key_from_page(page)
    if key:
        print(f"  Key found automatically.")
    return key


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

async def run(
    email: str,
    password: str,
    name: str,
    generate_new: bool,
    auth_type: str = "google_sso",
    totp_secret: str = "",
    batch: bool = False,
) -> bool:
    """
    Run the extractor for one account.
    Returns True on success, False on failure.
    batch=True suppresses interactive confirms (auto-saves if key found).
    """
    async with async_playwright() as pw:
        print("\nLaunching Firefox (headed for SSO compatibility)...")
        browser = await pw.firefox.launch(
            headless=False,
            slow_mo=80,
        )
        context = await browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:122.0) "
                "Gecko/20100101 Firefox/122.0"
            ),
            viewport={"width": 1280, "height": 800},
        )
        page = await context.new_page()

        # ------------------------------------------------------------------
        # Step 1: Navigate to Fathom login
        # ------------------------------------------------------------------
        print(f"\n[1/4] Navigating to {LOGIN_URL} ...")
        await page.goto(LOGIN_URL)
        await page.wait_for_load_state("domcontentloaded")
        await asyncio.sleep(1)

        submitted_email = await _fill_and_next(
            page,
            'input[type="email"], input[name="email"], input[placeholder*="email" i]',
            email,
            timeout=6_000,
        )
        if submitted_email:
            print("  Submitted email on Fathom login page.")
        else:
            print("  No Fathom email form found — may redirect directly to SSO.")

        await asyncio.sleep(2)

        # ------------------------------------------------------------------
        # Step 2: Handle login
        # ------------------------------------------------------------------
        print("\n[2/4] Handling login...")

        if auth_type == "google_sso":
            handled = await _handle_google_sso(page, email, password, totp_secret)
        elif auth_type == "email_password":
            # Fathom's own email/password form — email may already be submitted above;
            # just look for the password field.
            handled = await _fill_and_next(
                page,
                'input[type="password"]',
                password,
                timeout=8_000,
            )
            if not handled:
                print("  Could not find password field for email_password auth.")
        else:
            print(f"  Unknown auth_type '{auth_type}' — falling back to manual.")
            handled = False

        if not handled:
            print(f"\n  Login not automatically handled. Current URL: {page.url}")
            if batch:
                print("  Batch mode: cannot pause for manual login. Skipping account.")
                await browser.close()
                return False
            print("  Please complete the login in the browser window, then press Enter.")
            input("  Press Enter after you are logged in to Fathom: ")

        # ------------------------------------------------------------------
        # Step 3: Confirm login
        # ------------------------------------------------------------------
        print("\n[3/4] Confirming login...")
        logged_in = await _wait_for_fathom_dashboard(page)

        if not logged_in:
            print(f"\n  Warning: Could not confirm login. Current URL: {page.url}")
            if batch:
                print("  Batch mode: skipping account due to login failure.")
                await browser.close()
                return False
            choice = input("  Continue anyway? [y/N]: ").strip().lower()
            if choice != "y":
                await browser.close()
                return False
        else:
            print("  Login confirmed.")

        # ------------------------------------------------------------------
        # Step 4: Capture API key
        # ------------------------------------------------------------------
        print("\n[4/4] Capturing API key...")
        api_key = await _capture_api_key(page, generate_new)

        if not api_key:
            print("\n  Could not automatically capture the API key.")
            if batch:
                print("  Batch mode: skipping account — could not capture key.")
                await browser.close()
                return False
            print(f"  The browser is open at {page.url}")
            print("  Navigate to Settings > API Settings, generate a key if needed,")
            print("  then paste it below.")
            api_key = input("  Paste API key: ").strip()

        await browser.close()

    if not api_key:
        print("\nNo API key captured. Skipping.")
        return False

    preview = f"{api_key[:8]}...{api_key[-6:]}" if len(api_key) > 16 else "****"
    print(f"\nCaptured key: {preview}")

    if not batch:
        confirm = input("Save this key to accounts.json? [Y/n]: ").strip().lower()
        if confirm == "n":
            print("Not saved.")
            return False

    _upsert_account(email, name, api_key)
    return True


def main() -> None:
    print("=== Fathom API Key Extractor ===\n")

    args = sys.argv[1:]

    # ------------------------------------------------------------------
    # Batch CSV mode
    # ------------------------------------------------------------------
    if args and args[0] == "--csv":
        if len(args) < 2:
            print("ERROR: --csv requires a path argument.")
            print("  Example: python ... --csv scripts/run-once/fathom-logins.csv")
            sys.exit(1)

        csv_path = Path(args[1])
        if not csv_path.exists():
            print(f"ERROR: CSV file not found: {csv_path}")
            sys.exit(1)

        rows = load_csv(csv_path)
        if not rows:
            print("No valid rows found in CSV.")
            sys.exit(0)

        print(f"Loaded {len(rows)} account(s) from {csv_path}\n")
        results = {"ok": [], "fail": []}

        for row in rows:
            print(f"\n{'='*60}")
            print(f"Account: {row['email']} ({row['auth_type']})")
            print(f"{'='*60}")
            ok = asyncio.run(run(
                email=row["email"],
                password=row["password"],
                name=row["name"],
                generate_new=row["generate_new_key"],
                auth_type=row["auth_type"],
                totp_secret=row["totp_secret"],
                batch=True,
            ))
            (results["ok"] if ok else results["fail"]).append(row["email"])

        print(f"\n{'='*60}")
        print(f"Batch complete: {len(results['ok'])} succeeded, {len(results['fail'])} failed")
        if results["ok"]:
            print(f"  Saved: {', '.join(results['ok'])}")
        if results["fail"]:
            print(f"  Failed: {', '.join(results['fail'])}")
        return

    # ------------------------------------------------------------------
    # Single-account interactive mode
    # ------------------------------------------------------------------
    email = (args[0] if args else input("Fathom account email: ")).strip()
    name = input(f"Display name for this account [{email}]: ").strip() or email
    print("Auth type: (1) Google SSO  (2) Email/Password")
    auth_choice = input("Choice [1]: ").strip()
    auth_type = "email_password" if auth_choice == "2" else "google_sso"
    password = getpass.getpass("Password: ")
    totp_secret = ""
    if auth_type == "google_sso":
        totp_secret = input("TOTP secret (base32, blank to skip): ").strip()
    generate_new_input = input("Generate a NEW API key? [Y/n]: ").strip().lower()
    generate_new = generate_new_input != "n"

    ok = asyncio.run(run(
        email=email,
        password=password,
        name=name,
        generate_new=generate_new,
        auth_type=auth_type,
        totp_secret=totp_secret,
        batch=False,
    ))
    print("\nDone." if ok else "\nFailed.")


if __name__ == "__main__":
    main()
