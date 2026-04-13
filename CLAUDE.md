# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

fathom-sync is a Python CLI tool that syncs meeting recordings and transcripts from Fathom (a meeting recording platform) into a local SQLite database. It is designed for offline access, analysis, and archival across multiple Fathom accounts. Users run it on a schedule or manually to keep the local database current.

**Tech Stack:**
- Backend: Python 3.x (no framework)
- Database: SQLite (stdlib `sqlite3`)
- External API: fathom-python SDK (`fathom-python>=0.0.37`)
- Config: python-dotenv

---

## CRITICAL: Rules That Must Never Be Violated

- Never use naive datetimes — always use UTC-aware datetimes. The `_to_utc_aware()` helper in `sync.py` exists for this.
- Never call the Fathom API from `db.py`, `config.py`, or `run.py` — all API calls belong in `sync.py`.
- Never write raw SQL queries with string concatenation — use parameterized queries (`?` placeholders).
- Never bypass the `upsert_*` helper functions in `db.py` for database writes — they handle conflict resolution.
- Never commit `accounts.json` — it contains live API keys and is gitignored.
- Never remove the `raw_json` column from the `meetings` table — it is required for reprocessing without re-fetching from the API.

---

## Architecture Rules

**Module responsibilities:**
- `run.py` — CLI entry point only: argument parsing, loading config, iterating accounts, printing summaries. No direct DB queries or API calls.
- `config.py` — Config loading and validation only: reads `accounts.json` and `.env`. Returns typed dataclasses. No side effects.
- `db.py` — Schema definition and data access only: creates tables, provides `get_conn()` context manager, all upsert/query helpers. No business logic or API calls.
- `sync.py` — All sync logic: Fathom API integration, pagination, incremental window calculation, data extraction and transformation, calls to `db.py` helpers.

**Data flow:**
```
run.py → config.load_accounts()
run.py → db.init_db()
run.py → sync.sync_account() [for each account]
  sync.py → db.get_last_synced_at()
  sync.py → Fathom API (paginated)
  sync.py → db.upsert_meeting() / upsert_attendee() / upsert_action_item()
  sync.py → db.set_last_synced_at()
```

**Incremental sync window:** `last_synced_at - 1 hour` is used as the window start to avoid missing edge-case meetings. Never tighten this buffer without understanding the implications.

---

## Critical Policies

@.claude/rules/critical/refactor-integrity.md
@.claude/rules/critical/task-completion-standards.md
@.claude/rules/critical/unicode-handling.md
@.claude/rules/critical/git-collaboration.md
@.claude/rules/structure.md
@.claude/rules/reminders.md
@.claude/rules/agents/background-rules.md

---

## Testing Requirements

No test suite is currently configured. When adding tests:
- Use `pytest`
- Run: `pytest -v`
- New sync logic in `sync.py` should have unit tests mocking the Fathom SDK
- New DB helpers in `db.py` should test against an in-memory SQLite DB (`:memory:`)

---

## Conventions

**Naming:**
- Files: `snake_case.py`
- Functions: `snake_case`, private helpers prefixed with `_` (e.g., `_import_meeting`, `_extract_transcript`)
- DB columns: `snake_case`
- Accounts in config: identified by `email` field

**Error handling:**
- Individual meeting failures in `sync_account()` must be caught, counted, and reported — never allowed to abort the whole sync
- Account-level errors propagate to `run.py` for summary output
- Log suppression for noisy SDK loggers (`httpcore`, `httpx`) is intentional — do not remove

---

## Git Conventions

Commit format: `type(scope): description`

Types: `feat`, `fix`, `docs`, `refactor`, `test`, `chore`, `perf`

Scopes: `sync`, `db`, `config`, `cli`

---

## Development Commands

```bash
# Install dependencies
pip install -r requirements.txt

# Install Playwright browser (Firefox — required for SSO login automation)
playwright install firefox

# Run sync for all accounts
python run.py

# Run sync for a specific account
python run.py --account user@company.com

# Full sync (reset state and re-fetch all history)
python run.py --full

# Generate missing API keys via browser automation, then sync
python run.py --generate-keys

# Test run: sync only, limit to N meetings, skip backup
python run.py --sync-only --limit 5 --no-backup --account user@company.com

# Format Python files
black *.py

# Lint
python -m pylint *.py --disable=C,R
```

### Test venv setup

```bash
py -m venv .venv-test
.venv-test/Scripts/pip install fathom-python python-dotenv playwright flask requests
.venv-test/Scripts/playwright install firefox
```

**Note:** The browser layer (`browser.py`) always uses **Firefox**, not Chromium.
`playwright install chromium` will not work — always install `firefox`.

---

## What Claude Should NOT Do

- Do not modify the SQLite schema (`db.py`) without considering how existing data will be affected
- Do not install new dependencies without asking first
- Do not commit `accounts.json` or `.env` under any circumstances
- Do not refactor working code unless specifically asked
- Do not add a web server, API layer, or scheduling system unless explicitly requested
- Do not commit directly to `main`

---

## Current State

**Working:**
- Full sync and incremental sync for multiple accounts
- Pagination, transcript extraction, summary fetching, attendee and action item storage
- Raw JSON snapshot storage for reprocessing

**Known Issues:**
- No test suite exists
- No linter or formatter is enforced by CI

**Active Development:**
- Initial project — feature-complete for core sync use case
