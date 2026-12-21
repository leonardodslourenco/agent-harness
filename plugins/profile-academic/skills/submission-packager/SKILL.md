---
name: submission-packager
description: >-
  Runs pre-submission verification and deterministic repository hygiene checks
  (preflight.py), audits RUBRIC_CHECKLIST.md, generates a clean README.md, and
  prepares the submission branch. Activate when preparing final delivery or
  pre-submission review; DO NOT activate during normal development.
---

# Submission Packager

Audit the repository before final academic submission with deterministic checks and produce a reproducible `README.md`.

## Steps

1. **Audit rubric and run project verification:**
   - Read `RUBRIC_CHECKLIST.md` (if present), classify any remaining `- [ ]` items as **mandatory** vs. **bonus**, and verify every `- [x]` maps to real code/tests.
   - Run verification from the project root using [verify.py](../../../dev-harness/scripts/verify.py) (`python <path-to-verify.py> --cwd .`), or run the project's documented `build -> lint -> test` commands if `.agents/verify.json` is empty.

2. **Update `README.md`:**
   - Replace any template boilerplate with a concise, reproducible guide: **Overview & Architecture**, **Prerequisites**, **Setup**, **How to Run**, and **How to Test** (include only commands confirmed in Step 1).

3. **Run deterministic preflight audit:**
   - After updating `README.md`, run [preflight.py](../../../dev-harness/scripts/preflight.py) (`python <path-to-preflight.py> --cwd .`).
   - Fix all **`ERROR`** findings (exit `1`: tracked `.env*`, missing `.env` rules in local `.gitignore`, tracked junk artifacts, `gitleaks` findings).
   - Review every **`WARNING`** with the user (inactive `.githooks`, missing `gitleaks`, dirty working tree, or template files `AGENTS.md`/`.agents/`/`.githooks/`/`RUBRIC_CHECKLIST.md` to keep or exclude).

4. **Close Git cycle and deliver verdict:**
   - Confirm completed feature branches are integrated into `main`/`master`; apply final submission edits on `docs/submission`, create an English Conventional Commit locally, and pause before `git push` or `gh pr create`.
   - Report rubric coverage (`X/Y`), `preflight.py` summary, and verdict: `Ready for submission` or `Action required before submission`.
