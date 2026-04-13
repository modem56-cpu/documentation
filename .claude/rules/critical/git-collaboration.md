# Team Git Collaboration Rules

## Branching Strategy

GitHub Flow: feature branches off `main`, PR required, delete after merge.

## Branch Naming

Format: `type/scope-description`
Types: `feature`, `fix`, `hotfix`, `chore`, `docs`, `refactor`, `test`
Example: `feature/sync-incremental-window`, `fix/db-upsert-conflict`
Max 60 characters. No spaces. Kebab-case description.

## Commit Format

Conventional Commits: `type(scope): description`
Types: feat, fix, docs, chore, refactor, test, perf
Scopes: sync, db, config, cli
Example: `feat(sync): add configurable lookback window per account`
Subject line max 72 characters.

## Protected Branches

`main`:
- Direct pushes: blocked for all contributors
- PR required before merge
- No force push under any circumstances

## Merge Strategy

Squash and Merge for all feature/fix branches.

## Manager-Only Operations

The following require explicit confirmation before Claude executes:
- Modifying this `git-collaboration.md` file
- Force pushing to any branch
- Deleting branches other than the current feature branch after merge
