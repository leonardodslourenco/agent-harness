---
name: briefing-analyzer
description: >-
  Analyzes an academic project brief, PDF, or rubric, extracts all requirements
  and grading criteria into RUBRIC_CHECKLIST.md, and lists ambiguities before
  any code is written. Activate when given a brief, PDF, or rubric; DO NOT
  activate for isolated bug fixes, small tweaks, or standalone questions.
---

# Briefing Analyzer

Convert an academic assignment brief into a verifiable checklist (`RUBRIC_CHECKLIST.md`) and resolve open decisions before writing any code.

## Steps

1. **Extract all requirements** from the brief/PDF (including appendices, sample I/O, and grading weights):
   - **Functional:** required features, commands, endpoints, and use cases.
   - **Non-Functional:** performance, security, error handling, persistence, usability, and test expectations.
   - **Technical Constraints:** exact language/version, allowed or forbidden libraries, database, OS, or architecture.
   - **Grading & Deliverables:** rubric weights, penalties/bonuses, report, `README.md`, tests, and submission format.

2. **Create or update `RUBRIC_CHECKLIST.md`** at the repo root (on branch `docs/project-setup`) with atomic, testable `- [ ]` items:

```markdown
# Rubric Checklist — <Project Name>

## Technical Constraints
- [ ] <Mandatory language/version, libraries, architecture, or delivery rules>

## Milestone 1 — Foundation & Core Requirements (High Priority)
- [ ] <Core functional requirement> *(weight/criterion if stated)*

## Milestone 2 — Secondary Features
- [ ] <Functional requirement>

## Milestone 3 — Non-Functional, Tests & Quality
- [ ] <Validation, error handling, tests, performance>

## Milestone 4 — Deliverables & Submission
- [ ] <README, docs, repo hygiene, submission packaging>
```

   - Suggest exact values for any `[FILL PER PROJECT]` placeholders in `AGENTS.md` covered by the brief.

3. **List ambiguities and architecture decisions** concisely (numbered), proposing a 1-line recommended default for each.

4. **Stop and wait for explicit approval:**
   - Do **not** create or edit application code, tests, or build configs in this phase.
   - Ask the user to approve or adjust `RUBRIC_CHECKLIST.md` and answer the listed open decisions before proceeding.
