# Academic Profile Rules

- **Briefing Gate:** For projects with a formal brief or rubric, never write application code before `RUBRIC_CHECKLIST.md` exists at the repository root and is **explicitly approved by the user** (on conflict between a starter repo and the brief, the brief wins).
- **Exception:** Short labs, isolated exercises, or quick hotfixes without a formal brief may proceed directly after confirming scope in 1–2 lines.
- **Checklist Integrity:** When `RUBRIC_CHECKLIST.md` exists, mark `- [x]` only for items fully implemented and confirmed by real verification checks.
- **On-Demand Skills:**
  - `briefing-analyzer`: activate when given an assignment brief, PDF, or rubric to produce `RUBRIC_CHECKLIST.md` and list ambiguities before coding.
  - `submission-packager`: activate only when preparing the final submission or pre-submission audit (runs `preflight.py`, audits `RUBRIC_CHECKLIST.md`, updates `README.md`).
