"""
Automated Fathom API key generation via browser (Playwright/Firefox).

Uses Google SSO to log into Fathom, navigates to the API settings page,
creates a new API key, and returns it.

This module NEVER stores credentials in code. It reads them from config
or environment variables only.

Usage:
    from api_key_generator import generate_api_key
    api_key = generate_api_key(email, password)

CLI:
    python api_key_generator.py                           # all accounts missing a key
    python api_key_generator.py --account user@domain.com # specific account
    python api_key_generator.py --force                   # regenerate even if key exists
"""

import argparse
import logging
import os
import sys
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

FATHOM_API_SETTINGS_URL = "https://fathom.video/api_settings/new"
FATHOM_NEW_KEY_URL = "https://fathom.video/api_clients/new"
FATHOM_LOGIN_URL = "https://fathom.video/users/sign_in"
FATHOM_HOME_URL = "https://fathom.video/home"
NEW_KEY_NAME_PREFIX = "fathom-sync-auto"


def generate_api_key(
    email: str,
    google_password: Optional[str] = None,
    session_file: Optional[str] = None,
    # legacy aliases
    password: Optional[str] = None,
    session_state_path: Optional[str] = None,
) -> Optional[str]:
    # accept legacy param names
    google_password = google_password or password
    session_file = session_file or session_state_path
    """
    Log into Fathom and generate a new API key.

    Parameters
    ----------
    email:
        Fathom account email.
    password:
        Fathom account password (or Google password if using Google SSO).
        If None, reads from FATHOM_PASSWORD_{sanitized_email} env var.
    session_state_path:
        Path to a Playwright storage state JSON file. If the file exists
        and the session is still valid, skips login entirely.

    Returns
    -------
    The newly created API key string, or None on failure.
    """
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        logger.error("playwright is not installed. Run: pip install playwright && playwright install firefox")
        return None

    resolved_password = google_password or _resolve_password(email)

    with sync_playwright() as p:
        from browser import launch_browser, new_context, save_session, is_session_valid, virtual_display
        with virtual_display():
            browser = launch_browser(p)
            context = new_context(browser, email, session_file)
            page = context.new_page()

            try:
                needs_login = True

                # Only try to reuse an existing session if the file is present
                if session_file and Path(session_file).exists():
                    page.goto("https://fathom.video/app", timeout=20000)
                    page.wait_for_load_state("networkidle", timeout=15000)
                    if is_session_valid(page):
                        logger.info("Reusing existing session for %s", email)
                        needs_login = False

                if needs_login:
                    logger.info("No valid session for %s — logging in via Google SSO", email)
                    if not resolved_password:
                        logger.error("No password available for %s — cannot log in", email)
                        return None
                    _login(page, email, resolved_password)

                if not is_session_valid(page):
                    logger.error("Login failed for %s", email)
                    return None

                # Save session state after successful login
                if session_file:
                    save_session(context, session_file)

                api_key = _create_api_key(page, email)
                return api_key

            except Exception as e:
                logger.error("API key generation failed for %s: %s", email, e)
                return None
            finally:
                context.close()
                browser.close()


def _resolve_password(email: str) -> Optional[str]:
    """Look up password from env var."""
    safe = email.upper().replace("@", "_AT_").replace(".", "_")
    key = f"FATHOM_PASSWORD_{safe}"
    return os.getenv(key) or os.getenv("FATHOM_PASSWORD")


def _login(page, email: str, password: str) -> None:
    """Perform email/password login on Fathom."""
    logger.info("Navigating to login page")
    page.goto(FATHOM_LOGIN_URL, timeout=20000)
    page.wait_for_load_state("networkidle", timeout=15000)

    # Check for Google SSO button
    google_btn = page.query_selector('button:has-text("Sign in with Google")')
    if google_btn:
        _login_google(page, email, password)
    else:
        _login_email_password(page, email, password)

    page.wait_for_load_state("networkidle", timeout=20000)


def _login_email_password(page, email: str, password: str) -> None:
    """Fill in the email/password login form."""
    try:
        page.fill('input[type="email"], input[name="email"]', email)
        page.fill('input[type="password"], input[name="password"]', password)
        page.click('button[type="submit"], input[type="submit"]')
    except Exception as e:
        logger.error("Email/password login failed: %s", e)
        raise


def _login_google(page, email: str, password: str, twofa_timeout: int = 120) -> None:
    """
    Click 'Continue with Google' and complete the OAuth flow.

    This handles the standard Google OAuth popup/redirect flow including 2FA.
    If a 2FA prompt is detected, waits up to twofa_timeout seconds for the
    operator to complete it (e.g. via VNC).
    """
    try:
        with page.expect_navigation(timeout=30000):
            page.click('button:has-text("Sign in with Google")')

        # Fill Google email
        page.wait_for_selector('input[type="email"]', timeout=10000)
        page.fill('input[type="email"]', email)
        page.click('#identifierNext, button:has-text("Next")')

        # Fill Google password
        page.wait_for_selector('input[type="password"]', timeout=10000)
        page.fill('input[type="password"]', password)
        page.click('#passwordNext, button:has-text("Next")')

        page.wait_for_load_state("networkidle", timeout=10000)

        # Check for 2FA prompt
        twofa_selectors = [
            'input[name="totpPin"]',
            'input[aria-label*="code"]',
            'input[aria-label*="authenticator"]',
            '#totpNext',
        ]
        is_2fa = any(page.query_selector(sel) for sel in twofa_selectors)
        if is_2fa:
            print(f"[{email}] Waiting for 2FA — connect via VNC and complete login (timeout: {twofa_timeout}s)")
            try:
                page.wait_for_url("https://fathom.video/**", timeout=twofa_timeout * 1000)
            except Exception:
                raise RuntimeError(f"2FA timeout after {twofa_timeout}s for {email}")

        page.wait_for_load_state("networkidle", timeout=20000)
    except RuntimeError:
        raise
    except Exception as e:
        logger.error("Google SSO login failed: %s", e)
        raise


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s: %(message)s")

    parser = argparse.ArgumentParser(description="Generate Fathom API keys via browser automation")
    parser.add_argument("--account", metavar="EMAIL", help="Generate key for a specific account only")
    parser.add_argument("--force", action="store_true",
                        help="Regenerate key even if one already exists")
    args = parser.parse_args()

    from dotenv import load_dotenv
    load_dotenv()

    from config import load_accounts, save_accounts, get_db_path
    from db import get_conn, update_account_api_key

    try:
        accounts = load_accounts()
    except FileNotFoundError as e:
        print(f"Error: {e}")
        sys.exit(1)

    if args.account:
        accounts = [a for a in accounts if a.email.lower() == args.account.lower()]
        if not accounts:
            print(f"No account found: {args.account}")
            sys.exit(1)

    if not args.force:
        accounts = [a for a in accounts if not a.api_key]

    if not accounts:
        print("All accounts already have API keys. Use --force to regenerate.")
        sys.exit(0)

    print(f"Generating API keys for {len(accounts)} account(s)...")

    generated = 0
    skipped = 0
    failed_accounts = []

    db_path = get_db_path()

    for acct in accounts:
        if acct.needs_reauth:
            print(f"  Skipping {acct.email} — needs_reauth=True")
            skipped += 1
            continue
        print(f"  Generating key for {acct.email}...")
        try:
            key = generate_api_key(
                email=acct.email,
                google_password=acct.google_password,
                session_file=acct.session_file,
            )
            if key:
                acct.api_key = key
                try:
                    with get_conn(db_path) as conn:
                        update_account_api_key(conn, acct.email, key)
                except Exception:
                    pass
                generated += 1
                print(f"  Key generated for {acct.email}")
            else:
                failed_accounts.append((acct.email, "unknown error"))
        except RuntimeError as e:
            if "2FA timeout" in str(e):
                failed_accounts.append((acct.email, "2FA timeout"))
            else:
                failed_accounts.append((acct.email, str(e)))
        except Exception as e:
            failed_accounts.append((acct.email, str(e)))

    save_accounts(accounts)

    print("\nAPI Key Generation Summary")
    print(f"  Generated:               {generated}")
    print(f"  Skipped (key exists):    {skipped}")
    print(f"  Failed:                  {len(failed_accounts)}")
    for email, reason in failed_accounts:
        print(f"    - {email}: {reason}")

    if failed_accounts:
        sys.exit(1)


def _create_api_key(page, email: str) -> Optional[str]:
    """Navigate to the Fathom API key creation form and submit it."""
    from datetime import datetime, timezone

    ts = datetime.now(timezone.utc).strftime("%Y%m%d")
    key_name = f"{NEW_KEY_NAME_PREFIX}-{ts}"

    logger.info("Navigating to API key creation form for %s", email)
    page.goto(FATHOM_NEW_KEY_URL, timeout=20000)
    page.wait_for_load_state("networkidle", timeout=15000)

    # Fill in the key name
    name_input = page.query_selector('input[placeholder*="API Client"]')
    if not name_input:
        logger.error("Could not find API client name input on %s", FATHOM_NEW_KEY_URL)
        return None

    name_input.fill(key_name)

    # Submit the form — the key appears via JS on the same page, no navigation
    page.click('button[type="submit"]:has-text("Create API Client")')

    # Wait for the success banner
    try:
        page.wait_for_selector('text="Your API Key has been created!"', timeout=10000)
    except Exception:
        logger.warning("Success banner not detected for %s — will still attempt extraction", email)
        page.wait_for_timeout(3000)

    logger.info("Form submitted, extracting key for %s", email)

    # Parse the key out of the page body text.
    # The page renders: "API Key\n<key value>\nFor security reasons..."
    import re
    body_text = page.inner_text("body")
    # Look for the key between "API Key" and "For security reasons"
    match = re.search(r"API Key\n([A-Za-z0-9+/=._\-]{30,})\n", body_text)
    if match:
        api_key = match.group(1).strip()
        logger.info("API key generated successfully for %s", email)
        return api_key

    # Fallback: any token long enough to be a key
    for token in body_text.split():
        token = token.strip()
        if len(token) > 40 and re.match(r'^[A-Za-z0-9+/=._\-]+$', token):
            logger.info("API key (heuristic) found for %s", email)
            return token

    logger.error("Could not extract API key from page for %s (URL: %s)", email, page.url)
    return None


if __name__ == "__main__":
    main()
