# Proactive Git Management

Claude proactively manages version control using standard git patterns.

## Commits

All commits: conventional format `type(scope): description`
Types: feat, fix, docs, chore, refactor, test, perf
Scopes: sync, db, config, cli

Reference issues in commit body when applicable.

## Automatic Triggers

Claude will:
- **Complete significant work** -> commit with conventional format
- **Start risky refactor** -> create checkpoint branch first
- **Find a bug while working** -> note it before continuing (don't silently fix unrelated bugs)
- **Defer work** -> document in `.claude/task/context_session_*.md`
- **5+ files modified** -> suggest staged commit strategy

## Git Skills Reference

- **git:commit** - `/git:commit` - Guided conventional commit
- **git:branch** - `/git:branch` - Create properly named branch
- **git:status** - `/git:status` - Show project status

## Protected Branches

`master`:
- Direct pushes: require explicit user approval
- Force push: NEVER without explicit instruction
