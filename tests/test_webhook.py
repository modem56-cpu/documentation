"""
Tests for webhook_listener.py and sync.ingest_webhook_payload().

Uses Option 3: SDK's Fathom.verify_webhook() for signature verification tests.
DB ingestion tests use a temp-file SQLite database initialised with init_db().

Run with: pytest tests/test_webhook.py -v
"""

import json
import os
import tempfile
from datetime import datetime, timezone

import pytest

# ---------------------------------------------------------------------------
# Fixtures and helpers
# ---------------------------------------------------------------------------

# A stable base64-encoded 32-byte secret (NOT prefixed with whsec_).
# standardwebhooks strips the prefix if present; raw base64 also works.
TEST_SECRET = "dGVzdHNlY3JldGtleWZvcmZhdGhvbXN5bmMxMjM0NQ=="  # base64("testsecretkeyforfathomsync12345")


def _make_signed_headers(body: str, msg_id: str = "msg_test_001") -> dict:
    """Generate valid webhook headers for TEST_SECRET using standardwebhooks.Webhook.sign()."""
    from standardwebhooks import Webhook as StdWebhook

    wh = StdWebhook(TEST_SECRET)
    ts = datetime.now(timezone.utc)
    signature = wh.sign(msg_id=msg_id, timestamp=ts, data=body)
    return {
        "webhook-id": msg_id,
        "webhook-timestamp": str(int(ts.timestamp())),
        "webhook-signature": signature,
    }


SAMPLE_PAYLOAD = {
    "title": "Q1 Planning Call",
    "meeting_title": "Q1 Planning",
    "recording_id": 99001122,
    "url": "https://fathom.video/calls/99001122",
    "share_url": "https://fathom.video/share/abc123",
    "created_at": "2026-03-05T10:00:00Z",
    "scheduled_start_time": "2026-03-05T10:00:00Z",
    "scheduled_end_time": "2026-03-05T11:00:00Z",
    "recording_start_time": "2026-03-05T10:01:00Z",
    "recording_end_time": "2026-03-05T10:58:30Z",
    "calendar_invitees_domains_type": "one_or_more_external",
    "transcript_language": "en",
    "recorded_by": {
        "name": "Alice Test",
        "email": "alice@example.com",
        "email_domain": "example.com",
        "team": None,
    },
    "calendar_invitees": [
        {
            "name": "Bob External",
            "email": "bob@acme.com",
            "email_domain": "acme.com",
            "is_external": True,
            "matched_speaker_display_name": "Bob",
        },
        {
            "name": "Alice Test",
            "email": "alice@example.com",
            "email_domain": "example.com",
            "is_external": False,
            "matched_speaker_display_name": "Alice",
        },
    ],
    "transcript": [
        {
            "speaker": {"display_name": "Alice", "matched_calendar_invitee_email": "alice@example.com"},
            "text": "Good morning everyone.",
            "timestamp": "00:00:05",
        },
        {
            "speaker": {"display_name": "Bob", "matched_calendar_invitee_email": "bob@acme.com"},
            "text": "Thanks for having us.",
            "timestamp": "00:00:12",
        },
    ],
    "default_summary": {
        "template_name": "Chronological",
        "markdown_formatted": "### [Opening @ 0:00]\n\nAlice welcomed the team.",
    },
    "action_items": [
        {
            "description": "Send follow-up notes",
            "user_generated": False,
            "completed": False,
            "recording_timestamp": "00:42:10",
            "recording_playback_url": "https://fathom.video/calls/99001122?t=2530",
            "assignee": {
                "name": "Alice Test",
                "email": "alice@example.com",
                "team": None,
            },
        }
    ],
}


@pytest.fixture()
def tmp_db(tmp_path):
    """Create an initialised temp SQLite database and return its path."""
    from db import init_db

    db_path = str(tmp_path / "test.db")
    init_db(db_path)
    return db_path


# ---------------------------------------------------------------------------
# Signature verification tests (Option 3 — uses Fathom.verify_webhook)
# ---------------------------------------------------------------------------

class TestWebhookSignatureVerification:

    def test_valid_signature_passes(self):
        """verify_webhook accepts a correctly signed payload."""
        from fathom_python import Fathom

        body = json.dumps(SAMPLE_PAYLOAD)
        headers = _make_signed_headers(body)
        result = Fathom.verify_webhook(TEST_SECRET, headers, body)
        assert result["recording_id"] == SAMPLE_PAYLOAD["recording_id"]

    def test_tampered_body_fails(self):
        """verify_webhook rejects a payload that was modified after signing."""
        from fathom_python import Fathom
        from standardwebhooks import WebhookVerificationError

        body = json.dumps(SAMPLE_PAYLOAD)
        headers = _make_signed_headers(body)
        tampered = body.replace("Q1 Planning Call", "FAKE MEETING")
        with pytest.raises(WebhookVerificationError):
            Fathom.verify_webhook(TEST_SECRET, headers, tampered)

    def test_wrong_secret_fails(self):
        """verify_webhook rejects a valid signature produced with a different secret."""
        from fathom_python import Fathom
        from standardwebhooks import WebhookVerificationError

        body = json.dumps(SAMPLE_PAYLOAD)
        headers = _make_signed_headers(body)
        wrong_secret = "d3JvbmdzZWNyZXRrZXlmb3JmYXRob21zeW5jMTIz"
        with pytest.raises(WebhookVerificationError):
            Fathom.verify_webhook(wrong_secret, headers, body)

    def test_stale_timestamp_fails(self):
        """verify_webhook rejects a payload with a timestamp older than 5 minutes."""
        from fathom_python import Fathom
        from standardwebhooks import Webhook as StdWebhook, WebhookVerificationError

        body = json.dumps(SAMPLE_PAYLOAD)
        wh = StdWebhook(TEST_SECRET)
        old_ts = datetime.fromtimestamp(
            datetime.now(timezone.utc).timestamp() - 400,  # 400s > 300s tolerance
            tz=timezone.utc,
        )
        sig = wh.sign(msg_id="msg_stale", timestamp=old_ts, data=body)
        headers = {
            "webhook-id": "msg_stale",
            "webhook-timestamp": str(int(old_ts.timestamp())),
            "webhook-signature": sig,
        }
        with pytest.raises(WebhookVerificationError):
            Fathom.verify_webhook(TEST_SECRET, headers, body)

    def test_missing_headers_fails(self):
        """verify_webhook raises when required headers are absent."""
        from fathom_python import Fathom
        from standardwebhooks import WebhookVerificationError

        body = json.dumps(SAMPLE_PAYLOAD)
        with pytest.raises(WebhookVerificationError):
            Fathom.verify_webhook(TEST_SECRET, {}, body)


# ---------------------------------------------------------------------------
# ingest_webhook_payload tests
# ---------------------------------------------------------------------------

class TestIngestWebhookPayload:

    def test_meeting_row_created(self, tmp_db):
        """Ingesting a payload creates a meetings row with correct fields."""
        from sync import ingest_webhook_payload
        from db import get_conn, get_meeting

        ingest_webhook_payload(SAMPLE_PAYLOAD, "alice@example.com", tmp_db)

        with get_conn(tmp_db) as conn:
            row = get_meeting(conn, "99001122")

        assert row is not None
        row = dict(row)
        assert row["call_id"] == "99001122"
        assert row["title"] == "Q1 Planning Call"
        assert row["member_name"] == "Alice Test"
        assert row["member_email"] == "alice@example.com"
        assert row["fathom_url"] == "https://fathom.video/calls/99001122"
        assert row["duration_seconds"] == 3450  # 10:58:30 - 10:01:00

    def test_transcript_stored_and_normalized(self, tmp_db):
        """Transcript HH:MM:SS timestamps are converted to seconds."""
        from sync import ingest_webhook_payload
        from db import get_conn, get_meeting

        ingest_webhook_payload(SAMPLE_PAYLOAD, "alice@example.com", tmp_db)

        with get_conn(tmp_db) as conn:
            row = get_meeting(conn, "99001122")

        transcript = json.loads(row["transcript_json"])
        assert len(transcript) == 2
        assert transcript[0]["speaker"] == "Alice"
        assert transcript[0]["start_seconds"] == 5   # 00:00:05
        assert transcript[0]["text"] == "Good morning everyone."
        assert transcript[1]["speaker"] == "Bob"
        assert transcript[1]["start_seconds"] == 12  # 00:00:12

    def test_summary_template_name_preserved(self, tmp_db):
        """Summary type uses template_name from payload, not hardcoded 'overview'."""
        from sync import ingest_webhook_payload
        from db import get_conn, get_meeting

        ingest_webhook_payload(SAMPLE_PAYLOAD, "alice@example.com", tmp_db)

        with get_conn(tmp_db) as conn:
            row = get_meeting(conn, "99001122")

        summary = json.loads(row["summary_json"])
        assert summary["summaries"][0]["type"] == "Chronological"
        assert "Alice welcomed" in summary["summaries"][0]["content"]

    def test_action_items_in_summary_json(self, tmp_db):
        """Action items are included in summary_json, not silently dropped."""
        from sync import ingest_webhook_payload
        from db import get_conn, get_meeting

        ingest_webhook_payload(SAMPLE_PAYLOAD, "alice@example.com", tmp_db)

        with get_conn(tmp_db) as conn:
            row = get_meeting(conn, "99001122")

        summary = json.loads(row["summary_json"])
        assert len(summary["action_items"]) == 1
        assert summary["action_items"][0]["description"] == "Send follow-up notes"

    def test_action_items_stored_in_db(self, tmp_db):
        """Action items are upserted into the action_items table with user_generated."""
        from sync import ingest_webhook_payload
        from db import get_conn, get_action_items

        ingest_webhook_payload(SAMPLE_PAYLOAD, "alice@example.com", tmp_db)

        with get_conn(tmp_db) as conn:
            items = get_action_items(conn, "99001122")

        assert len(items) == 1
        item = dict(items[0])
        assert item["description"] == "Send follow-up notes"
        assert item["user_generated"] == 0
        assert item["completed"] == 0
        assert item["assignee_email"] == "alice@example.com"
        assert item["recording_timestamp"] == "00:42:10"

    def test_attendees_stored(self, tmp_db):
        """calendar_invitees are upserted into the attendees table."""
        from sync import ingest_webhook_payload
        from db import get_conn, get_attendees

        ingest_webhook_payload(SAMPLE_PAYLOAD, "alice@example.com", tmp_db)

        with get_conn(tmp_db) as conn:
            attendees = get_attendees(conn, "99001122")

        emails = {dict(a)["email"] for a in attendees}
        assert "bob@acme.com" in emails
        assert "alice@example.com" in emails

    def test_returns_stats(self, tmp_db):
        """ingest_webhook_payload returns correct counts."""
        from sync import ingest_webhook_payload

        stats = ingest_webhook_payload(SAMPLE_PAYLOAD, "alice@example.com", tmp_db)

        assert stats["transcript_segments"] == 2
        assert stats["action_items"] == 1
        assert stats["attendees"] == 2

    def test_idempotent(self, tmp_db):
        """Calling ingest twice does not duplicate rows."""
        from sync import ingest_webhook_payload
        from db import get_conn, get_action_items, get_attendees

        ingest_webhook_payload(SAMPLE_PAYLOAD, "alice@example.com", tmp_db)
        ingest_webhook_payload(SAMPLE_PAYLOAD, "alice@example.com", tmp_db)

        with get_conn(tmp_db) as conn:
            items = get_action_items(conn, "99001122")
            attendees = get_attendees(conn, "99001122")

        assert len(items) == 1
        assert len(attendees) == 2

    def test_missing_recording_id_raises(self, tmp_db):
        """Payload without recording_id raises ValueError."""
        from sync import ingest_webhook_payload

        bad_payload = {**SAMPLE_PAYLOAD}
        del bad_payload["recording_id"]
        with pytest.raises(ValueError, match="recording_id"):
            ingest_webhook_payload(bad_payload, "alice@example.com", tmp_db)

    def test_no_transcript(self, tmp_db):
        """Payload with no transcript stores NULL transcript_json."""
        from sync import ingest_webhook_payload
        from db import get_conn, get_meeting

        payload = {**SAMPLE_PAYLOAD, "transcript": []}
        ingest_webhook_payload(payload, "alice@example.com", tmp_db)

        with get_conn(tmp_db) as conn:
            row = get_meeting(conn, "99001122")

        assert row["transcript_json"] is None

    def test_no_summary(self, tmp_db):
        """Payload with no default_summary stores NULL summary_json when no action items."""
        from sync import ingest_webhook_payload
        from db import get_conn, get_meeting

        payload = {**SAMPLE_PAYLOAD, "default_summary": None, "action_items": []}
        ingest_webhook_payload(payload, "alice@example.com", tmp_db)

        with get_conn(tmp_db) as conn:
            row = get_meeting(conn, "99001122")

        assert row["summary_json"] is None


# ---------------------------------------------------------------------------
# _find_account helper
# ---------------------------------------------------------------------------

class TestFindAccount:

    def test_finds_by_email(self):
        from webhook_listener import _find_account
        from config import Account

        accounts = [
            Account(email="alice@example.com", google_password="", display_name="Alice",
                    api_key=None, session_file=""),
            Account(email="bob@example.com", google_password="", display_name="Bob",
                    api_key=None, session_file=""),
        ]
        result = _find_account("alice@example.com", accounts)
        assert result.display_name == "Alice"

    def test_case_insensitive(self):
        from webhook_listener import _find_account
        from config import Account

        accounts = [
            Account(email="Alice@Example.COM", google_password="", display_name="Alice",
                    api_key=None, session_file=""),
        ]
        assert _find_account("alice@example.com", accounts) is not None

    def test_not_found_returns_none(self):
        from webhook_listener import _find_account

        assert _find_account("nobody@example.com", []) is None
