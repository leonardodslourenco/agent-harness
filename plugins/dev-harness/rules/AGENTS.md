# Dev Harness Rules

- **Language:** Reply to the user in **European Portuguese (PT-PT)**. Write source code, identifiers, technical comments, commits (Conventional Commits), and PR titles in **English** unless project specs say otherwise.
- **Proportionality Tiers:**
  - **Tier 0** *(trivial/hotfix <= ~20 lines)*: single agent + active hooks; no spec or diff review needed.
  - **Tier 1** *(standard feature or bug)*: single agent + `.agents/verify.json` (run [verify.py](../scripts/verify.py) with `python <path-to-verify.py> --cwd .` or let the `Stop` hook run it); `diff-reviewer` optional.
  - **Tier 2** *(epic, formal brief, or structural change)*: approved checklist + 1 dedicated branch/PR per milestone + `verify.py` + mandatory cold `diff-reviewer` pass before commit/PR.
- **Disciplined Debugging:** Reproduce bugs deterministically (minimal failing test or command) before fixing, and include a regression test with the fix.
- **Verification:** Keep `.agents/verify.json` configured with real `build -> lint -> test` commands. Fix real failures without silencing warnings or deleting tests; stop after 3 consecutive failed attempts without progress and report the blocker.
- **Scope & Risk:** Stay strictly within the requested task. Ask explicit confirmation before destructive or high-impact changes (deleting files, schema/DB migrations, adding dependencies, or out-of-scope refactors).
- **Git Discipline:** Never work directly on `main`/`master` and never bypass hooks (`--no-verify`, `core.hooksPath`, `GIT_CONFIG_*`). Create atomic local commits on a dedicated branch (`feat/`, `fix/`, `refactor/`, `docs/`), present a concise summary (files, checks, branch/commit, suggested PR title), and wait for explicit user approval before `git push` or `gh pr create`.
