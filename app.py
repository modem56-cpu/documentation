"""
Flask admin UI for fathom-sync.

Provides:
  /                - Dashboard (sync stats, recent run summary)
  /accounts        - List and manage accounts
  /accounts/new    - Add a new account
  /accounts/<email>/edit - Edit an account
  /sync            - Trigger sync + view live progress
  /reports         - Browse HTML sync reports
  /failures        - View failed sync runs

Protected by HTTP Basic Auth (ADMIN_USER / ADMIN_PASSWORD env vars).

Usage:
    python app.py
    ADMIN_USER=admin ADMIN_PASSWORD=secret python app.py
"""

import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path

from flask import (
    Flask, render_template, request, redirect, url_for,
    flash, Response, jsonify, abort,
)
from dotenv import load_dotenv

load_dotenv()

app = Flask(__name__)
app.secret_key = os.getenv("FLASK_SECRET_KEY", os.urandom(32))

BASE_DIR = Path(__file__).parent


# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------

def _check_auth(username: str, password: str) -> bool:
    expected_user = os.getenv("ADMIN_USER", "admin")
    expected_pass = os.getenv("ADMIN_PASSWORD", "")
    if not expected_pass:
        return True  # No password set — open access (dev mode)
    return username == expected_user and password == expected_pass


def _require_auth():
    return Response(
        "Authentication required",
        401,
        {"WWW-Authenticate": 'Basic realm="fathom-sync admin"'},
    )


def require_auth(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        auth = request.authorization
        if not auth or not _check_auth(auth.username, auth.password):
            return _require_auth()
        return f(*args, **kwargs)
    return decorated


# ---------------------------------------------------------------------------
# DB / config helpers
# ---------------------------------------------------------------------------

def _db_path() -> str:
    from config import get_db_path
    return get_db_path()


def _get_conn():
    from db import get_conn
    return get_conn(_db_path())


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.route("/")
@require_auth
def dashboard():
    from db import get_conn, get_sync_runs, count_meetings, list_accounts
    from config import get_db_path

    db_path = get_db_path()
    try:
        with get_conn(db_path) as conn:
            recent_runs = get_sync_runs(conn, limit=5)
            total_meetings = count_meetings(conn)
            accounts = list_accounts(conn)
    except Exception as e:
        recent_runs = []
        total_meetings = 0
        accounts = []

    return render_template(
        "dashboard.html",
        recent_runs=[dict(r) for r in recent_runs],
        total_meetings=total_meetings,
        total_accounts=len(accounts),
    )


@app.route("/accounts")
@require_auth
def accounts():
    from db import get_conn, list_accounts, count_meetings
    from config import get_db_path

    db_path = get_db_path()
    with get_conn(db_path) as conn:
        accts = list_accounts(conn)
        result = []
        for a in accts:
            d = dict(a)
            d["meeting_count"] = count_meetings(conn, account_email=d["email"])
            result.append(d)

    return render_template("accounts.html", accounts=result)


@app.route("/accounts/new", methods=["GET", "POST"])
@require_auth
def account_new():
    if request.method == "POST":
        email = request.form.get("email", "").strip()
        display_name = request.form.get("display_name", "").strip()
        api_key = request.form.get("api_key", "").strip() or None
        google_password = request.form.get("password", "").strip() or ""

        if not email:
            flash("Email is required", "error")
            return redirect(url_for("account_new"))

        from config import load_accounts, save_accounts, Account
        try:
            accounts_list = load_accounts()
        except FileNotFoundError:
            accounts_list = []

        # Check for duplicate
        if any(a.email.lower() == email.lower() for a in accounts_list):
            flash(f"Account {email} already exists", "error")
            return redirect(url_for("account_new"))

        accounts_list.append(Account(
            email=email,
            display_name=display_name,
            api_key=api_key,
            google_password=google_password,
            session_file="",
        ))
        save_accounts(accounts_list)
        flash(f"Account {email} added", "success")
        return redirect(url_for("accounts"))

    return render_template("account_form.html", account=None, action="New")


@app.route("/accounts/<path:email>/edit", methods=["GET", "POST"])
@require_auth
def account_edit(email: str):
    from config import load_accounts, save_accounts

    try:
        all_accounts = load_accounts()
    except FileNotFoundError:
        flash("accounts.json not found", "error")
        return redirect(url_for("accounts"))

    acct = next((a for a in all_accounts if a.email.lower() == email.lower()), None)
    if not acct:
        abort(404)

    if request.method == "POST":
        acct.display_name = request.form.get("display_name", "").strip()
        new_key = request.form.get("api_key", "").strip()
        if new_key:
            acct.api_key = new_key
        new_pass = request.form.get("password", "").strip()
        if new_pass:
            acct.google_password = new_pass
        save_accounts(all_accounts)
        flash(f"Account {email} updated", "success")
        return redirect(url_for("accounts"))

    return render_template("account_form.html", account=acct, action="Edit")


@app.route("/accounts/<path:email>/delete", methods=["POST"])
@require_auth
def account_delete(email: str):
    from config import load_accounts, save_accounts, get_session_dir

    try:
        all_accounts = load_accounts()
    except FileNotFoundError:
        flash("accounts.json not found", "error")
        return redirect(url_for("accounts"))

    updated = [a for a in all_accounts if a.email.lower() != email.lower()]
    if len(updated) == len(all_accounts):
        abort(404)

    save_accounts(updated)

    session_dir = Path(get_session_dir())
    session_file = session_dir / f"{email}.json"
    if session_file.exists():
        try:
            session_file.unlink()
        except OSError:
            pass

    flash(f"Account {email} deleted", "success")
    return redirect(url_for("accounts"))


@app.route("/sync", methods=["GET", "POST"])
@require_auth
def sync_view():
    if request.method == "POST":
        cmd = [sys.executable, str(BASE_DIR / "run.py")]
        if request.form.get("sync_only"):
            cmd.append("--sync-only")
        if request.form.get("full"):
            cmd.append("--full")
        if request.form.get("scrape_only"):
            cmd.append("--scrape-only")
        if request.form.get("no_backup"):
            cmd.append("--no-backup")
        account = request.form.get("account", "").strip()
        if account:
            cmd.extend(["--account", account])

        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                cwd=str(BASE_DIR),
            )
            output, _ = proc.communicate(timeout=3600)
            success = proc.returncode == 0
        except subprocess.TimeoutExpired:
            output = "Sync timed out after 60 minutes"
            success = False
        except Exception as e:
            output = f"Failed to start sync: {e}"
            success = False

        return render_template("sync.html", output=output, success=success, ran=True)

    from config import load_accounts
    try:
        account_list = load_accounts()
    except FileNotFoundError:
        account_list = []

    return render_template("sync.html", output=None, success=None, ran=False,
                           accounts=account_list)


def _get_reports_dir() -> Path:
    return Path(os.getenv("FATHOM_REPORTS_DIR", str(BASE_DIR / "reports")))


@app.route("/reports")
@require_auth
def reports_view():
    reports_dir = _get_reports_dir()
    reports = []
    if reports_dir.exists():
        for f in sorted(reports_dir.glob("sync_report_*.html"), reverse=True)[:50]:
            stat = f.stat()
            reports.append({
                "name": f.name,
                "size": stat.st_size,
                "modified": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(),
                "url": url_for("report_file", filename=f.name),
            })

    return render_template("reports.html", reports=reports)


@app.route("/reports/<path:filename>")
@require_auth
def report_file(filename: str):
    from flask import send_from_directory

    reports_dir = _get_reports_dir()
    return send_from_directory(str(reports_dir), filename)



@app.route("/failures")
@require_auth
def failures_view():
    from db import get_conn, get_failures
    from config import get_db_path

    db_path = get_db_path()
    with get_conn(db_path) as conn:
        failure_rows = get_failures(conn)

    return render_template("failures.html",
                           failures=[dict(f) for f in failure_rows])


if __name__ == "__main__":
    port = int(os.getenv("ADMIN_PORT", "5000"))
    debug = os.getenv("FLASK_DEBUG", "false").lower() in ("1", "true", "yes")
    if not os.getenv("ADMIN_PASSWORD"):
        print("WARNING: ADMIN_PASSWORD is not set. The admin UI is open to anyone on the network.")
        print("         Set ADMIN_PASSWORD in .env to require authentication.")
    print(f"Starting fathom-sync admin on http://localhost:{port}")
    app.run(host="0.0.0.0", port=port, debug=debug)
