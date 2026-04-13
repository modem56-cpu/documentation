"""
Shared Playwright browser utilities for fathom-sync.

Provides:
  - launch_browser()    - start Firefox with correct settings
  - new_context()       - load or create a browser context with optional session state
  - is_session_valid()  - check whether the current page is authenticated
  - virtual_display()   - context manager for Xvfb on headless Linux
"""

import logging
import os
from contextlib import contextmanager
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

FATHOM_BASE_URL = "https://fathom.video"
LOGIN_URL = f"{FATHOM_BASE_URL}/users/sign_in"


def _is_headless() -> bool:
    val = os.getenv("FATHOM_HEADLESS", "true").lower()
    return val not in ("0", "false", "no")


def launch_browser(playwright):
    """
    Launch a Firefox browser instance.

    Reads FATHOM_HEADLESS (default: true) to decide whether to run headless.
    On Linux with FATHOM_HEADLESS=false, caller should wrap in virtual_display().
    """
    headless = _is_headless()
    logger.debug("Launching Firefox (headless=%s)", headless)
    return playwright.firefox.launch(
        headless=headless,
        args=["--no-sandbox"] if not headless else [],
    )


def new_context(browser, email: str, session_state_path: Optional[str] = None):
    """
    Create a new browser context.

    If session_state_path is provided and the file exists, the stored cookies/
    local-storage are loaded (allows resuming a logged-in session).
    Otherwise a fresh context is returned.

    Parameters
    ----------
    browser:
        A Playwright Browser instance.
    email:
        Account email — used to derive a default session state path if none given.
    session_state_path:
        Explicit path to a Playwright storage state JSON file.
    """
    # Derive default session state path from email
    if session_state_path is None:
        safe_email = email.replace("@", "_at_").replace(".", "_")
        session_dir = Path(os.getenv("FATHOM_SESSION_DIR", ".sessions"))
        session_state_path = str(session_dir / f"{safe_email}.json")

    state_file = Path(session_state_path)
    if state_file.exists():
        logger.debug("Loading session state from %s", session_state_path)
        return browser.new_context(storage_state=session_state_path)

    logger.debug("No session state found at %s — starting fresh", session_state_path)
    return browser.new_context()


def save_session(context, session_state_path: str) -> None:
    """Persist the current browser context session state to disk."""
    state_file = Path(session_state_path)
    state_file.parent.mkdir(parents=True, exist_ok=True)
    context.storage_state(path=session_state_path)
    logger.debug("Session state saved to %s", session_state_path)


def is_session_valid(page) -> bool:
    """
    Return True if the page is authenticated (not showing a login wall).

    Uses both URL patterns and DOM presence checks. Fathom may keep the URL
    at /app while rendering a Google SSO login wall, so URL-only checks are
    insufficient — we also look for login-related elements on the page.
    """
    url = page.url
    if not url:
        return False
    if "accounts.google.com" in url:
        return False
    login_patterns = ("/users/sign_in", "/login", "/auth", "/sign-in", "/signin")
    if any(p in url for p in login_patterns):
        return False
    # Positive check: if a Fathom sign-in button is present, session is invalid
    try:
        if page.query_selector('button:has-text("Sign in with Google")'):
            logger.debug("Login wall detected: 'Sign in with Google' button found")
            return False
    except Exception:
        pass
    return True


def wait_for_dashboard(page, timeout: int = 15000) -> bool:
    """
    Navigate to Fathom and wait for the dashboard to load.

    Returns True if successfully on dashboard, False if redirected to login.
    """
    try:
        page.goto(FATHOM_BASE_URL, timeout=timeout)
        page.wait_for_load_state("networkidle", timeout=timeout)
        return is_session_valid(page)
    except Exception as e:
        logger.warning("wait_for_dashboard failed: %s", e)
        return False


@contextmanager
def virtual_display(width: int = 1920, height: int = 1080):
    """
    Context manager that starts an Xvfb virtual display on Linux.

    On Windows or when DISPLAY is already set, this is a no-op.
    Requires: pip install pyvirtualdisplay (and Xvfb system package on Linux)
    """
    import platform
    if platform.system() == "Windows" or os.getenv("DISPLAY"):
        yield
        return

    try:
        from pyvirtualdisplay import Display
        display = Display(visible=False, size=(width, height))
        display.start()
        logger.debug("Xvfb virtual display started (%dx%d)", width, height)
        try:
            yield
        finally:
            display.stop()
            logger.debug("Xvfb virtual display stopped")
    except ImportError:
        logger.warning("pyvirtualdisplay not installed — running without virtual display")
        yield
