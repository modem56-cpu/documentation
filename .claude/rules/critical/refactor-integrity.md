# CRITICAL: Refactor Integrity — Post-Implementation Completion Gate

**After any large coding run (plan, orchestrator phase, workflow cycle, or multi-file implementation), you MUST pass all three checks before marking the work complete.** This is not a planning tool — it is a completion standard. Work is not done until these pass.

This extends `task-completion-standards.md`. "Tests pass" is necessary but not sufficient. The implementation must also be clean, fully wired, and free of deferred debt.

---

## When This Gate Applies

Run these checks after:
- Completing an orchestrator phase or sub-phase
- Finishing a plan that touched 3+ files
- Any refactor, migration, or v2 replacement
- Any workflow cycle that modifies services, routes, or models
- Resuming and completing work that was previously in-flight

**You do not need to run this after:**
- Single-file bug fixes
- Documentation-only changes
- Test additions with no production code changes

---

## The Three Completion Checks

### Check 1: No Deferred Schema Work

The implementation must not leave schema debt behind. Specifically, what you just wrote or modified must not contain:

- New `# TODO: implement`, `# TODO: extract`, or `# TODO: wire` comments on code paths that matter
- Fields hardcoded to `""`, `[]`, or `None` where real values were required by the spec
- Silent data drops (`logger.warning("X not yet implemented")`) in ingestion or processing paths
- New COALESCE shims for property name mismatches that should have been backfilled
- v1 model compatibility re-exports added without a documented removal plan

**The question**: *Did this implementation leave schema work deferred that the spec required to be done?*

**Required answer:**
```
SCHEMA CHECK: PASS
  -- or --
SCHEMA CHECK: FAIL
  [file:line] — what was deferred — was it in spec? Y/N
```

---

### Check 2: No Duplicate or Orphaned Data Flows

The implementation must not leave the codebase with two competing paths for the same concern. After a refactor or v2 replacement:

- The old path must be removed, not left running in parallel
- If old code was intentionally kept (backward compat), it must be documented with a removal date/condition — not just left silently alive
- No new registry, service, or handler was created alongside an existing one without retiring the old one
- APScheduler and Temporal must not both run the same jobs
- A task that "creates task via ActionPipeline" and a task that "creates task inline" must not both exist for the same trigger

**The question**: *Does the codebase now have two ways to do the same thing, where previously there was one — or where the old one should have been removed?*

**Required answer:**
```
DATA FLOW CHECK: PASS
  -- or --
DATA FLOW CHECK: FAIL
  [old path] still active alongside [new path] — old path should have been removed — severity
```

---

### Check 3: Full End-to-End Wiring

The implementation must be callable from its actual entry point in production, not just internally consistent. Specifically:

- Every new service is injected at its call site (not just instantiated in isolation)
- Every new prompt, template, or model improvement is reachable from the scheduled/production path (not just the direct API path)
- Constructor arguments are correct at every call site — no `SomeService()` with missing required args
- Optional parameters that activate features are actually passed, not always `None`
- Frontend pages with new UI have working API calls, not `// TODO: wire`
- If a Temporal activity was changed, the change reaches production (scheduled path), not just the manual trigger

**Mandatory caller verification (non-skippable, when code-index is available):**

For any task that creates new helper modules or DB helpers, run `mcp__code-index__find_callers` on each new function before marking the wiring check PASS. If the tool returns zero non-test production callers, the gate FAILS.

- "Tests pass" does NOT satisfy the wiring check
- A helper with 20 test callers and zero production callers is scaffolding, not an implementation

**The question**: *Can every improvement you just made actually execute in production through the normal code path?*

**Required answer:**
```
WIRING CHECK: PASS
  Caller evidence: [find_callers output showing production path]
  -- or --
WIRING CHECK: FAIL
  [caller:line] — calls [old/stub path] — [new path] never reached — runtime impact
  find_callers on [function]: [0 production callers found]
```

---

## Completion Gate Format

Include this block in every implementation summary, orchestrator phase completion, and workflow cycle result:

```markdown
## Refactor Integrity Gate

**Check 1 — Schema**: PASS | FAIL: [details]
**Check 2 — Data Flows**: PASS | FAIL: [details]
**Check 3 — Wiring**: PASS | FAIL: [details]

**Gate**: PASSED — work is complete.
  -- or --
**Gate**: FAILED — work is NOT complete. Remaining items:
  1. [item] — [file:line] — [what must be done to pass]
```

**If the gate fails, the task status is `in_progress`, not `completed`.** The remaining items become the next task(s) before any new feature work starts.

---

## The Standard

Lazy implementations have a pattern:
- New service written, old service never removed
- New prompt written, Temporal still calls the old one
- New field added to model, ingestion still never populates it
- Feature "implemented" with `action_pipeline=None` at every call site

These are not "follow-up tasks." They are unfinished work that makes the spec claim false. The spec said the feature works. If the wiring isn't there, the feature doesn't work. It's not done.

**A feature that exists but cannot be reached from production is not implemented. It is scaffolding.**
