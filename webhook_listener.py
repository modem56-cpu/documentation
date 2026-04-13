"""
Fathom webhook listener for fathom-sync.

Receives real-time meeting-complete events from Fathom, verifies signatures,
ingests the payload into SQLite, and triggers an immediate video download.

The listener is complementary to run.py (scheduled sync):
  - webhook_listener.py  handles new meetings in real time
  - run.py               catches up on missed events / historical backfill

Usage:
    # One-time setup: register webhooks for all accounts
    python webhook_listener.py --register-webhooks --url http://YOUR_VM_IP:8765/webhook

    # Start the listener (runs forever)
    python webhook_listener.py [--port 8765]

    # Dry-run: print what would be registered without calling the API
    python webhook_listener.py --register-webhooks --url http://... --dry-run
"""

import argparse
import json
import logging
import os
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

logger = logging.getLogger(__name__)

WEBHOOK_PATH = "/webhook"
DEFAULT_PORT = int(os.getenv("WEBHOOK_PORT", "8765"))


# ---------------------------------------------------------------------------
# Account lookup
# ---------------------------------------------------------------------------

def _find_account(email: str, accounts: list):
    """Return the Account matching email (case-insensitive), or None."""
    for acct in accounts:
        if acct.email.lower() == email.lower():
            return acct
    return None


# ---------------------------------------------------------------------------
# HTTP handler factory
# ---------------------------------------------------------------------------

def _make_handler(accounts: list, db_path: str, nas_base: str):
    """Return a BaseHTTPRequestHandler subclass bound to the given config."""

    class WebhookHandler(BaseHTTPRequestHandler):

        def log_message(self, fmt, *args):  # silence default access log
            logger.debug("http %s %s", self.address_string(), fmt % args)

        def do_POST(self):  # noqa: N802
            length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(length)

            # ACK immediately — Fathom retries on non-2xx responses.
            # Processing happens after the response is sent.
            self.send_response(200)
            self.end_headers()

            try:
                payload = json.loads(body)
            except (ValueError, TypeError) as exc:
                logger.error("[webhook] Failed to parse JSON body: %s", exc)
                return

            if self.path != WEBHOOK_PATH:
                logger.warning("[webhook] Unexpected path %s — ignoring", self.path)
                return

            self._dispatch(body, payload)

        def _dispatch(self, body: bytes, payload: dict) -> None:
            call_id = str(payload.get("recording_id", "(unknown)"))
            recorded_by = payload.get("recorded_by") or {}
            account_email = recorded_by.get("email", "")

            logger.info(
                "[webhook] POST /webhook -- recording_id=%s account=%s",
                call_id, account_email,
            )

            account = _find_account(account_email, accounts)
            if not account:
                logger.warning(
                    "[webhook] No matching account for email=%s — ignoring", account_email
                )
                return

            if not account.webhook_secret:
                logger.error(
                    "[webhook] Account %s has no webhook_secret — cannot verify signature",
                    account_email,
                )
                return

            # Verify Fathom HMAC signature
            headers = {
                "webhook-id": self.headers.get("webhook-id", ""),
                "webhook-timestamp": self.headers.get("webhook-timestamp", ""),
                "webhook-signature": self.headers.get("webhook-signature", ""),
            }
            try:
                from fathom_python import Fathom
                Fathom.verify_webhook(account.webhook_secret, headers, body.decode("utf-8"))
            except Exception as exc:
                logger.warning(
                    "[webhook] Signature verification FAILED for %s: %s", account_email, exc
                )
                return

            logger.info("[webhook] Verified OK -- %s / %s", account_email, call_id)

            # Ingest payload into SQLite + write sidecars
            try:
                from sync import ingest_webhook_payload
                stats = ingest_webhook_payload(payload, account_email, db_path, nas_base)
                logger.info("[webhook] Ingested: %s", stats)
            except Exception as exc:
                logger.error("[webhook] Ingestion failed for call_id=%s: %s", call_id, exc)
                return

            # Trigger targeted video download
            try:
                from db import get_conn, get_meeting
                from scraper import scrape_one

                fathom_url = payload.get("url") or f"https://fathom.video/calls/{call_id}"
                with get_conn(db_path) as conn:
                    row = get_meeting(conn, call_id)
                folder = dict(row).get("folder_path") if row else None

                if folder:
                    logger.info("[webhook] Scrape triggered: call_id=%s", call_id)
                    result = scrape_one(
                        call_id=call_id,
                        fathom_url=fathom_url,
                        dest_folder=folder,
                        db_path=db_path,
                        session_path=account.session_file or None,
                        email=account_email,
                    )
                    logger.info("[webhook] Scrape result: %s", result)
                else:
                    logger.warning(
                        "[webhook] No folder_path for call_id=%s — skipping scrape", call_id
                    )
            except Exception as exc:
                logger.error("[webhook] Scrape failed for call_id=%s: %s", call_id, exc)

    return WebhookHandler


# ---------------------------------------------------------------------------
# Webhook registration
# ---------------------------------------------------------------------------

def register_webhooks(accounts: list, destination_url: str, dry_run: bool = False) -> None:
    """
    Register a Fathom webhook for each account that doesn't already have one.

    Stores webhook_id and webhook_secret back into accounts.json on success.
    Skips accounts that already have a webhook_secret (idempotent).
    """
    from fathom_python import Fathom
    from fathom_python.models import security, createwebhookop
    from config import save_accounts

    changed = False
    for account in accounts:
        if not account.api_key:
            logger.warning("[%s] Skipping — no API key", account.email)
            continue

        if account.webhook_secret:
            logger.info(
                "[%s] Already registered (webhook_id=%s) — skipping",
                account.email, account.webhook_id,
            )
            continue

        if dry_run:
            print(f"  [DRY RUN] Would register webhook for {account.email} -> {destination_url}")
            continue

        sec = security.Security(api_key_auth=account.api_key)
        client = Fathom(security=sec)
        try:
            webhook = client.create_webhook(
                destination_url=destination_url,
                triggered_for=[createwebhookop.CreateWebhookTriggeredFor.MY_RECORDINGS],
                include_transcript=True,
                include_summary=True,
                include_action_items=True,
                include_crm_matches=False,
            )
            account.webhook_id = webhook.id
            account.webhook_secret = webhook.secret
            changed = True
            print(f"  [{account.email}] Webhook registered: {webhook.id}")
        except Exception as exc:
            logger.error("[%s] Registration failed: %s", account.email, exc)
            print(f"  [{account.email}] Registration FAILED: {exc}")

    if changed:
        save_accounts(accounts)
        print("accounts.json updated with webhook credentials.")
    elif not dry_run:
        print("No new webhooks registered (all accounts already have one, or registration failed).")


# ---------------------------------------------------------------------------
# Server
# ---------------------------------------------------------------------------

def run_server(port: int, db_path: str, nas_base: str, accounts: list) -> None:
    """Start the webhook HTTP listener. Blocks until KeyboardInterrupt."""
    handler_class = _make_handler(accounts, db_path, nas_base)
    server = HTTPServer(("0.0.0.0", port), handler_class)
    print(f"Webhook listener started on port {port} (path={WEBHOOK_PATH})")
    logger.info("Listening on 0.0.0.0:%d%s", port, WEBHOOK_PATH)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nWebhook listener stopped.")
        server.server_close()


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s: %(message)s",
        stream=sys.stderr,
    )

    parser = argparse.ArgumentParser(description="Fathom webhook listener / registration")
    parser.add_argument(
        "--port", type=int, default=DEFAULT_PORT,
        help=f"Port to listen on (default: {DEFAULT_PORT}, env: WEBHOOK_PORT)",
    )
    parser.add_argument(
        "--register-webhooks", action="store_true",
        help="Register webhooks for all accounts and exit",
    )
    parser.add_argument(
        "--url", metavar="URL",
        help="Destination URL for webhook registration (required with --register-webhooks)",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="With --register-webhooks: print actions without calling the API",
    )
    args = parser.parse_args()

    from dotenv import load_dotenv
    load_dotenv()

    from config import load_accounts, get_db_path, get_nas_mount
    from db import init_db

    try:
        accounts = load_accounts()
    except FileNotFoundError as exc:
        print(f"Error: {exc}")
        sys.exit(1)

    db_path = get_db_path()
    nas_base = get_nas_mount()

    if args.register_webhooks:
        if not args.url and not args.dry_run:
            print("Error: --url is required with --register-webhooks")
            sys.exit(1)
        destination_url = args.url or "http://localhost:8765/webhook"
        print(f"Registering webhooks -> {destination_url}")
        register_webhooks(accounts, destination_url, dry_run=args.dry_run)
        sys.exit(0)

    init_db(db_path)
    run_server(args.port, db_path, nas_base, accounts)


if __name__ == "__main__":
    main()
