# CRITICAL: Background Agent Output Handling

When running multiple background agents (via `run_in_background: true`), **NEVER use TaskOutput**. This WILL exceed the context window and crash the session.

## Required Pattern

1. **In the agent prompt**: Instruct the agent to save a summary report to `.claude/docs/`
2. **Launch**: Use `run_in_background: true`
3. **Wait**: System reminders will notify when `status: completed`
4. **Read**: Read the saved report file - **NEVER use TaskOutput**

## Agent Prompt MUST Include

```
Save your findings to .claude/docs/[topic]-summary.md with:
- Key findings (bullet points)
- Recommendations
- File paths referenced
Keep the summary under 100 lines.
```

## WRONG (will crash)

```
- Launch 5 background agents
- TaskOutput on agent 1 (reads full conversation history)
- TaskOutput on agent 2 (reads full conversation history)
- ... context window exceeded, crash
```

## RIGHT

```
- Launch agents with prompt requiring summary file output
- Wait for system reminders showing "status: completed"
- Read .claude/docs/agent1-summary.md
- Read .claude/docs/agent2-summary.md
- ... context stays manageable
```

## Model Selection for Agents

When launching agents via Task tool, specify the model parameter:
- `model: "haiku"` - Exploration, file search, simple tasks
- `model: "sonnet"` - Implementation, research, code review (DEFAULT FOR MOST WORK)
- Omit model param (Opus) - ONLY for complex architectural decisions
