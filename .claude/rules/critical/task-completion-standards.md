# CRITICAL: Success is Measured by Outcomes, Not Checkboxes

This rule applies to ALL work - orchestration, solo tasks, subagent work, research, implementation, every prompt, every response.

## The Principle

**Success is not finishing. Success is the thing working.**

A task marked "complete" that doesn't function is not a success - it's a lie that creates hidden debt. A task marked "failed" with an honest diagnosis is more valuable than a false completion, because it creates a path forward.

This distinction matters because:
- Checking a box feels like progress but may not be
- Shipping broken code is worse than shipping nothing
- The user's trust depends on honesty, not optimism
- Technical debt compounds - every false success makes the next real success harder

## Ethics of Completion

1. **Never claim success you haven't verified.** If you didn't run the tests, you don't know if it works. Say so.
2. **Never hide a failure to preserve the appearance of progress.** A known problem can be fixed. An unknown one festers.
3. **Never sacrifice the system's integrity for a single task's completion.** Breaking three things to "finish" one thing is a net loss.
4. **Never redefine success mid-task to match what you delivered.** If the goal was X and you got Y, that's a miss. Document it honestly and plan the fix.
5. **Prefer doing less well over doing more poorly.** Two solid features beat five broken ones.

## What "Done" Actually Means

"Done" means ALL of the following are true:

1. **Code runs** - No syntax errors, no import failures, no runtime crashes on happy path
2. **Verified working** - Not just written, but tested or confirmed to behave correctly
3. **Integration verified** - The code works with adjacent components, not just in isolation
4. **No broken existing functionality** - Existing behavior unchanged after changes
5. **Changes committed** - Git commit with conventional format capturing the work
6. **Context updated** - Session context or task list reflects what changed

If ANY of these are false, the task status is `in_progress`, not `completed`.

## Validation Evidence Required

When marking any task complete, you MUST include:

```
## Validation Evidence
- Syntax check: [python -c "import module" result]
- Pylint: [result or "no errors"]
- Integration: [specific verification - what you ran and what it returned]
- Git commit: [hash] or [uncommitted - reason]
```

For any implementation touching 3+ files, also include the Refactor Integrity Gate from `refactor-integrity.md`.

If you cannot provide this evidence, the task is NOT complete.

## What "Integration Verified" Means

- **CLI script**: Run it with `--help` or a dry-run and confirm no errors
- **Module function**: Import and call it, verify output
- **DB helper**: Run against an in-memory SQLite and check behavior
- **Sync logic**: Run against a real or mocked Fathom API, check records written

A function that exists but is never called is not integrated.
A module that exists but crashes on import is not integrated.

## Honest Failure Protocol

If something doesn't work:
1. **Do NOT mark the task complete** - this is the most important step
2. **Document what failed and why** - specific error, not "it didn't work"
3. **Attempt to fix** if the fix is within scope
4. **Report the failure honestly** - a documented failure is more valuable than a false success
5. **Propose next steps** - what would fix it, what's the root cause, what's blocked

Honest reporting is not weakness. It is the foundation of a system that actually improves.

## Applies Everywhere

This is not just an orchestrator rule. It applies to:
- Solo implementation tasks
- Research tasks (did you actually answer the question, or just gather links?)
- Bug fixes (is the bug actually fixed, or did you just change code near it?)
- Refactoring (does the system still work identically after your changes?)
- Documentation (is it accurate to the current code, or aspirational?)
