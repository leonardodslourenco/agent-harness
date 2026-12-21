---
name: handoff
description: >-
  Generates a concise, verifiable session handoff document to continue work in
  a fresh conversation or another assistant without losing decisions or repo
  state. Activate ONLY when the user explicitly asks for a handoff or session
  transition; DO NOT activate automatically during normal work.
---

# Session Handoff

Compile a compact, grounded summary so a fresh session can resume immediately without duplicating work or relying on stale assumptions.

## Steps

1. **Gather live repository state** before writing:
   - Active branch, tracking status, and uncommitted changes (`git status -sb`) plus recent commits (`git log -n 5 --oneline`).
   - Progress in any active checklist (`RUBRIC_CHECKLIST.md`, `DESIGN_PLAN.md`, or `SPEC_CHECKLIST.md` if present).
   - Latest verified build, lint, and test results (explicitly state if checks were not run after the latest edits).
   - Reference files by relative path and commit hash instead of pasting large code blocks.

2. **Output a copy-ready Markdown block** with this structure:

```markdown
# Handoff — <Project Name>
*Generated: <YYYY-MM-DD HH:MM UTC>*

> Note for the next session: verify live Git status, files, and test output before assuming nothing changed.

## Next Objective
- <Immediate goal or next milestone>

## Current State
- **Branch / HEAD:** `<branch>` (`<short-hash>`, remote sync state)
- **Working tree:** <clean or short list of modified files>
- **Checklist progress:** `X/Y` completed in `<checklist file>` *(or "N/A")*
- **Last verification:** <pass/fail summary and commands run, or "Not run since latest edits">

## Approved Decisions
- <Confirmed architecture, stack, or scope decisions>

## Discarded Approaches
- <What was tried and rejected, to prevent repeating dead ends (or "None")>

## Open Blockers or Questions
- <Pending bugs, risks, or unresolved decisions (or "None")>

## Entry Point
- **Read first:** `AGENTS.md`, <key files>
- **Next command / skill:** <first command or skill to run>
```

3. **Security & delivery:**
   - **Zero secrets:** redact any API keys, tokens, passwords, or private credentials before outputting.
   - Deliver the handoff directly in the chat reply. If the user asks to save it to disk, write to a system temp directory outside the repository — **never commit** temporary handoff files.
