# Important Reminders

- **CRITICAL - Model Delegation**: Always use `model: "sonnet"` for implementation tasks, `model: "haiku"` for simple searches. Reserve Opus (no model param) ONLY for complex architecture decisions. This is a cost control requirement.
- **CRITICAL - Background Agents**: Agent prompts MUST save summary to `.claude/docs/`. Wait for system reminder showing `status: completed`, then read the file. **NEVER use TaskOutput** - it returns full conversation history and crashes the session.
- **Module Boundaries**: API calls only in `sync.py`. DB writes only via `upsert_*` in `db.py`. Config loading only in `config.py`. CLI only in `run.py`.
- **Context Sessions**: Track progress in `.claude/task/context_session_*.md` (use most recent)
- **Datetime Safety**: All datetimes must be UTC-aware. Use `_to_utc_aware()` or `datetime.now(timezone.utc)`. BANNED: `datetime.now()`, `datetime.utcnow()`, `datetime.today()`
- **SQL Safety**: Parameterized queries only (`?` placeholders). Never string concatenation.
- **Upsert Only**: All DB writes go through `upsert_meeting()`, `upsert_attendee()`, `upsert_action_item()`. Never raw INSERT.
- **raw_json is permanent**: The `raw_json` column on meetings is never removed - it enables reprocessing without re-fetching.
- **Unicode**: Never use emojis or non-ASCII in code, log messages, or print statements.
- **File I/O**: Always `encoding='utf-8'` on file operations.
