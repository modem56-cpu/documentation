"""
Sync report generation for fathom-sync.

SyncReporter collects per-account results during a pipeline run and generates:
  - HTML report  (human-readable, inline CSS, collapsible sections)
  - Markdown summary
  - JSON data file
  - SQLite sync_runs / sync_run_accounts rows (via db.py helpers)
"""

import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional


# ---------------------------------------------------------------------------
# Status taxonomy (spec 011)
# ---------------------------------------------------------------------------

SUCCESS = "SUCCESS"
SUCCESS_PARTIAL = "SUCCESS_PARTIAL"
FAILED_SESSION_EXPIRED = "FAILED_SESSION_EXPIRED"
FAILED_INVALID_API_KEY = "FAILED_INVALID_API_KEY"
FAILED_WRONG_PASSWORD = "FAILED_WRONG_PASSWORD"
FAILED_2FA_TIMEOUT = "FAILED_2FA_TIMEOUT"
FAILED_ACCOUNT_NOT_FOUND = "FAILED_ACCOUNT_NOT_FOUND"
FAILED_NAS_WRITE = "FAILED_NAS_WRITE"
FAILED_NETWORK = "FAILED_NETWORK"
FAILED_UNKNOWN = "FAILED_UNKNOWN"
SKIPPED_NO_KEY = "SKIPPED_NO_KEY"
SKIPPED_INACTIVE = "SKIPPED_INACTIVE"
SKIPPED_NEEDS_REAUTH = "SKIPPED_NEEDS_REAUTH"

# Status strings that require needs_reauth to be set in accounts.json
REAUTH_STATUSES = {
    FAILED_SESSION_EXPIRED,
    FAILED_WRONG_PASSWORD,
    FAILED_2FA_TIMEOUT,
}


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------

@dataclass
class AccountResult:
    email: str
    display_name: str
    status: str
    meetings_imported: int = 0
    meetings_skipped: int = 0
    errors: int = 0
    error_messages: List[str] = field(default_factory=list)
    started_at: Optional[str] = None
    finished_at: Optional[str] = None


@dataclass
class SyncReport:
    run_id: Optional[int]
    started_at: str
    finished_at: Optional[str]
    accounts: List[AccountResult] = field(default_factory=list)
    notes: Optional[str] = None

    @property
    def overall_status(self) -> str:
        if not self.accounts:
            return "empty"
        statuses = {a.status for a in self.accounts}
        if any(s.startswith("FAILED") for s in statuses):
            return "FAILED"
        if any(s in (SUCCESS_PARTIAL, "partial") for s in statuses):
            return "PARTIAL"
        return "SUCCESS"

    @property
    def total_meetings(self) -> int:
        return sum(a.meetings_imported for a in self.accounts)

    @property
    def total_errors(self) -> int:
        return sum(a.errors for a in self.accounts)


# ---------------------------------------------------------------------------
# SyncReporter
# ---------------------------------------------------------------------------

class SyncReporter:
    """
    Accumulates account results during a sync pipeline run and produces reports.

    Usage:
        reporter = SyncReporter(run_id=42)
        reporter.start_account("user@co.com", "Jane Smith")
        reporter.finish_account("user@co.com", "success", imported=5)
        paths = reporter.write_reports("/path/to/reports")
    """

    def __init__(self, run_id: Optional[int] = None):
        self.run_id = run_id
        self._started_at = _now_iso()
        self._finished_at: Optional[str] = None
        self._accounts: Dict[str, AccountResult] = {}
        self._notes: Optional[str] = None
        self._report: Optional[SyncReport] = None  # cached after first finish()

    def start_account(self, email: str, display_name: str = "") -> None:
        self._accounts[email] = AccountResult(
            email=email,
            display_name=display_name or email,
            status="running",
            started_at=_now_iso(),
        )

    def finish_account(
        self,
        email: str,
        status: str,
        meetings_imported: int = 0,
        meetings_skipped: int = 0,
        errors: int = 0,
        error_messages: Optional[List[str]] = None,
    ) -> None:
        acct = self._accounts.get(email)
        if not acct:
            acct = AccountResult(email=email, display_name=email, status=status)
            self._accounts[email] = acct
        acct.status = status
        acct.meetings_imported = meetings_imported
        acct.meetings_skipped = meetings_skipped
        acct.errors = errors
        acct.error_messages = error_messages or []
        acct.finished_at = _now_iso()

    def set_notes(self, notes: str) -> None:
        self._notes = notes

    def finish(self) -> SyncReport:
        """Build and cache the SyncReport. Idempotent — returns the same report on repeated calls."""
        if self._report is None:
            self._finished_at = _now_iso()
            self._report = SyncReport(
                run_id=self.run_id,
                started_at=self._started_at,
                finished_at=self._finished_at,
                accounts=list(self._accounts.values()),
                notes=self._notes,
            )
        return self._report

    def write_reports(self, reports_dir: Optional[str] = None) -> Dict[str, str]:
        """
        Write HTML, Markdown, and JSON reports to disk.

        Writes to {FATHOM_NAS_MOUNT}/_reports/ if NAS is configured,
        otherwise falls back to reports_dir or a local 'reports/' directory.

        Returns a dict: {'html': path, 'markdown': path, 'json': path}
        """
        report = self.finish()  # idempotent — safe to call again in run.py

        nas_mount = os.getenv("FATHOM_NAS_MOUNT", "")
        if nas_mount and os.path.isdir(nas_mount):
            out_dir = Path(nas_mount) / "_reports"
        elif reports_dir:
            out_dir = Path(reports_dir)
        else:
            out_dir = Path("reports")

        out_dir.mkdir(parents=True, exist_ok=True)

        ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        base = f"sync_report_{ts}"

        paths = {}

        # JSON
        json_path = out_dir / f"{base}.json"
        _write_json(report, json_path)
        paths["json"] = str(json_path)

        # Markdown
        md_path = out_dir / f"{base}.md"
        _write_markdown(report, md_path)
        paths["markdown"] = str(md_path)

        # HTML
        html_path = out_dir / f"{base}.html"
        _write_html(report, html_path)
        paths["html"] = str(html_path)

        print(f"Reports written to {out_dir}")
        return paths


# ---------------------------------------------------------------------------
# Report serialisers
# ---------------------------------------------------------------------------

def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _write_json(report: SyncReport, path: Path) -> None:
    data = {
        "run_id": report.run_id,
        "started_at": report.started_at,
        "finished_at": report.finished_at,
        "overall_status": report.overall_status,
        "total_meetings": report.total_meetings,
        "total_errors": report.total_errors,
        "accounts": [
            {
                "email": a.email,
                "display_name": a.display_name,
                "status": a.status,
                "meetings_imported": a.meetings_imported,
                "meetings_skipped": a.meetings_skipped,
                "errors": a.errors,
                "error_messages": a.error_messages,
                "started_at": a.started_at,
                "finished_at": a.finished_at,
            }
            for a in report.accounts
        ],
        "notes": report.notes,
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


def _write_markdown(report: SyncReport, path: Path) -> None:
    lines = [
        f"# Fathom Sync Report",
        f"",
        f"**Status**: {report.overall_status}  ",
        f"**Started**: {report.started_at}  ",
        f"**Finished**: {report.finished_at or 'in progress'}  ",
        f"**Meetings Imported**: {report.total_meetings}  ",
        f"**Total Errors**: {report.total_errors}  ",
        f"",
        f"## Accounts",
        f"",
    ]
    for a in report.accounts:
        icon = {"success": "[OK]", "partial": "[PARTIAL]", "failed": "[FAIL]",
                "skipped": "[SKIP]"}.get(a.status, "[?]")
        lines.append(f"### {icon} {a.display_name} ({a.email})")
        lines.append(f"- Status: {a.status}")
        lines.append(f"- Imported: {a.meetings_imported}, Skipped: {a.meetings_skipped}, Errors: {a.errors}")
        if a.error_messages:
            lines.append("- Errors:")
            for msg in a.error_messages:
                lines.append(f"  - {msg}")
        lines.append("")

    if report.notes:
        lines += ["## Notes", "", report.notes, ""]

    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


_STATUS_COLORS = {
    "SUCCESS": "#16a34a",
    "PARTIAL": "#d97706",
    "FAILED": "#dc2626",
    "success": "#16a34a",
    "partial": "#d97706",
    "failed": "#dc2626",
    "skipped": "#64748b",
    "running": "#2563eb",
    "empty": "#94a3b8",
}


def _status_badge(status: str) -> str:
    color = _STATUS_COLORS.get(status, "#94a3b8")
    return (
        f'<span style="background:{color};color:#fff;padding:2px 8px;'
        f'border-radius:4px;font-size:12px;font-weight:600;">{status.upper()}</span>'
    )


def _write_html(report: SyncReport, path: Path) -> None:
    overall_color = _STATUS_COLORS.get(report.overall_status, "#94a3b8")

    action_banner = ""
    if "FAIL" in report.overall_status:
        action_banner = (
            '<div style="background:#dc2626;color:#fff;padding:12px 20px;'
            'border-radius:6px;margin-bottom:20px;font-weight:700;">'
            'ACTION REQUIRED: One or more accounts failed. Review errors below.'
            '</div>'
        )

    account_rows = ""
    for i, a in enumerate(report.accounts):
        color = _STATUS_COLORS.get(a.status, "#94a3b8")
        error_list = ""
        if a.error_messages:
            items = "".join(f"<li>{_esc(msg)}</li>" for msg in a.error_messages)
            error_list = f'<ul style="margin:4px 0 0 16px;color:#dc2626;">{items}</ul>'

        account_rows += f"""
        <tr>
          <td style="padding:8px 12px;border-bottom:1px solid #e2e8f0;">
            <strong>{_esc(a.display_name)}</strong><br>
            <small style="color:#64748b;">{_esc(a.email)}</small>
          </td>
          <td style="padding:8px 12px;border-bottom:1px solid #e2e8f0;">{_status_badge(a.status)}</td>
          <td style="padding:8px 12px;border-bottom:1px solid #e2e8f0;text-align:center;">{a.meetings_imported}</td>
          <td style="padding:8px 12px;border-bottom:1px solid #e2e8f0;text-align:center;">{a.meetings_skipped}</td>
          <td style="padding:8px 12px;border-bottom:1px solid #e2e8f0;text-align:center;color:{'#dc2626' if a.errors else 'inherit'};">{a.errors}</td>
        </tr>
        """
        if error_list:
            account_rows += f"""
        <tr>
          <td colspan="5" style="padding:4px 12px 12px 12px;border-bottom:1px solid #e2e8f0;background:#fef2f2;">
            {error_list}
          </td>
        </tr>
        """

    notes_section = ""
    if report.notes:
        notes_section = f"""
        <div style="margin-top:24px;padding:16px;background:#f8fafc;border-radius:6px;">
          <h3 style="margin:0 0 8px 0;font-size:14px;color:#475569;">Notes</h3>
          <p style="margin:0;white-space:pre-wrap;">{_esc(report.notes)}</p>
        </div>
        """

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Fathom Sync Report</title>
  <style>
    * {{ box-sizing: border-box; }}
    body {{ font-family: -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;
            margin: 0; padding: 24px; background: #f1f5f9; color: #1e293b; }}
    .card {{ background: #fff; border-radius: 8px; padding: 24px;
              box-shadow: 0 1px 3px rgba(0,0,0,.1); margin-bottom: 20px; }}
    h1 {{ margin: 0 0 4px 0; font-size: 22px; }}
    h2 {{ margin: 0 0 16px 0; font-size: 16px; color: #475569; border-bottom: 1px solid #e2e8f0; padding-bottom: 8px; }}
    table {{ width: 100%; border-collapse: collapse; font-size: 14px; }}
    th {{ background: #f8fafc; padding: 10px 12px; text-align: left; font-weight: 600;
           font-size: 12px; text-transform: uppercase; color: #64748b; border-bottom: 2px solid #e2e8f0; }}
    .stat {{ display: inline-block; padding: 12px 20px; background: #f8fafc;
              border-radius: 6px; margin-right: 12px; margin-bottom: 12px; }}
    .stat-val {{ font-size: 24px; font-weight: 700; color: {overall_color}; display: block; }}
    .stat-lbl {{ font-size: 11px; text-transform: uppercase; color: #94a3b8; }}
  </style>
</head>
<body>
  <div class="card">
    <h1>Fathom Sync Report</h1>
    <p style="color:#64748b;margin:4px 0 16px 0;">
      Started: {report.started_at or '—'} &nbsp;|&nbsp;
      Finished: {report.finished_at or 'in progress'} &nbsp;|&nbsp;
      Run ID: {report.run_id or '—'}
    </p>
    {action_banner}
    <div>
      <span class="stat">
        <span class="stat-val">{_status_badge(report.overall_status)}</span>
        <span class="stat-lbl">Overall</span>
      </span>
      <span class="stat">
        <span class="stat-val">{report.total_meetings}</span>
        <span class="stat-lbl">Meetings Imported</span>
      </span>
      <span class="stat">
        <span class="stat-val">{len(report.accounts)}</span>
        <span class="stat-lbl">Accounts</span>
      </span>
      <span class="stat">
        <span class="stat-val" style="color:{'#dc2626' if report.total_errors else '#16a34a'};">{report.total_errors}</span>
        <span class="stat-lbl">Errors</span>
      </span>
    </div>
  </div>

  <div class="card">
    <h2>Account Results</h2>
    <table>
      <thead>
        <tr>
          <th>Account</th>
          <th>Status</th>
          <th style="text-align:center;">Imported</th>
          <th style="text-align:center;">Skipped</th>
          <th style="text-align:center;">Errors</th>
        </tr>
      </thead>
      <tbody>
        {account_rows}
      </tbody>
    </table>
  </div>

  {notes_section}
</body>
</html>
"""
    with open(path, "w", encoding="utf-8") as f:
        f.write(html)


def _esc(text: str) -> str:
    """Minimal HTML escaping for report content."""
    if not text:
        return ""
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )
