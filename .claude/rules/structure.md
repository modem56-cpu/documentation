# File Structure Enforcement

When creating or moving files, apply these rules:

## Where Things Go

- New Python modules: project root (alongside `run.py`, `db.py`, etc.)
- One-time data scripts: `scripts/run-once/YYYY-MM-DD_description.py`
- Schema migrations: `scripts/migrations/NNN-description.py` (never delete)
- Session outputs from Claude: `.claude/docs/YYYY-MM-DD_[topic]/NNN-description-type.md`
- Feature specs: `.claude/doc/[feature-name]/`
- Permanent reference docs: `.claude/docs/shared/`

## File Naming

- Python files: `snake_case.py`
- Markdown docs: `kebab-case.md`
- Session outputs: `NNN-description-type.md` (e.g., `001-sync-audit-summary.md`)
- Run-once scripts: `YYYY-MM-DD_description.py`

## Never Create

- Files directly in `.claude/docs/` root (use a dated subfolder)
- Files with spaces in names
- New top-level Python modules without discussing the architecture impact

## When Asked to Create a Script

Ask: "Will this run more than once?"
- No → `scripts/run-once/YYYY-MM-DD_description.py`
- Yes → project root or `scripts/` as appropriate
