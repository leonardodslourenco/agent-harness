# Agent Harness (`leonardodslourenco/workflow`)

Unified **Google Antigravity native plugin bundle + minimal per-project template** with zero script duplication inside application repositories.

## Architecture

| Path | Activation | Purpose |
| :--- | :--- | :--- |
| `plugins/dev-core/` | **Global** (`~/.gemini/config/plugins.json`) | Globally safe: strictly read-only `diff-reviewer` subagent (`[read_file, send_message]`) + clean `handoff` skill. **Zero hooks, zero rules.** |
| `plugins/dev-harness/` | **Per-project opt-in** (`.agents/plugins.json`) | Lifecycle hooks (`SessionStart`, `PreInvocation`, `PreToolUse`, `Stop`), Tiers 0/1/2 rules, `verify.py`, minimal `guard.py`, and `preflight.py`. |
| `plugins/profile-academic/` | **Per-project opt-in** (`.agents/plugins.json`) | `RUBRIC_CHECKLIST.md` gate + `briefing-analyzer` and `submission-packager` skills. |
| `plugins/profile-design/` | **Per-project opt-in** (`.agents/plugins.json`) | `DESIGN.md` token rules (Mode A/B, anti-slop), `contrast.py` (WCAG 2.1), `check_tokens.py`, and `design-spec` / `ui-craft-audit` skills. |
| `template/` | **Copied into new projects** | Minimal project scaffold (0 harness Python): `AGENTS.md`, `.agents/verify.json`, `.agents/plugins.json.example`, `.gitignore`, `.gitattributes`, POSIX `.githooks/`, autonomous `.github/workflows/ci.yml`. |
| `tests/` | **This repo only** | Schema, hook lifecycle, script, and Git hook test suite (`tests/test_harness.py`). |

## Prerequisites

- **`python` on `PATH` (Python 3.10+):** plugin hooks invoke `python scripts/...` directly with no shell fallback chains. On Debian/Ubuntu, install `python-is-python3` so `python` resolves to Python 3.
- **POSIX `sh`** (Linux, macOS, or Git Bash on Windows) for `.githooks/pre-commit` and `.githooks/pre-push`.
- **Recommended:** [`gitleaks`](https://github.com/gitleaks/gitleaks#installing) for staged commit scanning (`REQUIRE_GITLEAKS=1` makes it mandatory) and full history checks in `preflight.py`.

## Setup

### 1. Clone once and enable `dev-core` globally

Clone this repository once to `~/agent-harness`:

**Windows (PowerShell):**
```powershell
git clone https://github.com/leonardodslourenco/workflow.git "$HOME\agent-harness"
```

**Linux / macOS:**
```bash
git clone https://github.com/leonardodslourenco/workflow.git ~/agent-harness
```

Register **only `dev-core`** globally in `~/.gemini/config/plugins.json` (never enable `dev-harness` globally so external repos are not affected):

```json
{
  "entries": [
    {
      "path": "~/agent-harness/plugins",
      "include_only": [
        "dev-core"
      ]
    }
  ]
}
```

### 2. Bootstrap a new project from `template/`

Copy `template/` into your project root, enable `.githooks/`, and create a **gitignored** `.agents/plugins.json` to opt into the plugins that project needs.

**Windows (PowerShell):**
```powershell
Get-ChildItem -Path "$HOME\agent-harness\template" -Force | Copy-Item -Destination . -Recurse -Force
Copy-Item -Path ".\.agents\plugins.json.example" -Destination ".\.agents\plugins.json"
git config core.hooksPath .githooks
```

**Linux / macOS:**
```bash
cp -R ~/agent-harness/template/. .
cp .agents/plugins.json.example .agents/plugins.json
chmod +x .githooks/pre-commit .githooks/pre-push
git config core.hooksPath .githooks
```

Edit `.agents/plugins.json` to choose the active profile(s) for that repository (kept in `.gitignore` so machine-local `~/...` paths never break collaborators or CI):

```json
{
  "entries": [
    {
      "path": "~/agent-harness/plugins",
      "include_only": [
        "dev-harness",
        "profile-academic"
      ]
    }
  ]
}
```

*(Add `"profile-design"` for UI/frontend projects, or use both profiles together.)*

Then fill in the `[FILL PER PROJECT]` placeholders in `AGENTS.md`, configure real `build -> lint -> test` commands in `.agents/verify.json`, mirror them in `.github/workflows/ci.yml`, and enable a GitHub Ruleset on `main` (PR required, status checks required, no force-push).

### 3. GitHub Copilot Compatibility

GitHub Copilot (Agent Mode) reads `AGENTS.md` (and any skills explicitly copied into `.agents/skills/` if desired). Antigravity plugins (`.agents/plugins.json`) and lifecycle hooks (`hooks.json`) are **Antigravity-only** — keeping `.agents/plugins.json` gitignored ensures Copilot and other contributors see a clean repository.

## Testing This Harness

```bash
python -m py_compile plugins/dev-harness/scripts/guard.py plugins/dev-harness/scripts/verify.py plugins/dev-harness/scripts/preflight.py plugins/profile-design/scripts/contrast.py plugins/profile-design/scripts/check_tokens.py tests/test_harness.py
ruff check --select E4,E7,E9,F,B plugins/ tests/
python -m unittest discover -s tests -v
python plugins/dev-harness/scripts/preflight.py
```

## Archiving Retired Repositories

Once this unified harness is merged into `main`, archive the superseded repositories manually (preserving their Git history read-only):

```bash
gh repo archive leonardodslourenco/workflow-design --yes
gh repo archive leonardodslourenco/workflow-staff --yes
```

*(Or via GitHub Web UI: **Settings → General → Danger Zone → Archive this repository**.)*
